"""Tested-merge queue: land `merge:ready` PRs on the base branch only after their merged result passed.

For each group of PRs (oldest first) the bot builds the temporary branch `<base>-test/<numbers>` = current base + the PR
heads (merge commits, no force push), dispatches the check workflows on it and reads the required jobs. Green: every PR
lands as exactly that tested tip (the base ref is advanced to it, never forced). Red: the group is split into halves; a single red PR is refused with a comment.
`wait: hold` (default) polls in this run until the checks end; `wait: release` ends the run after the dispatch and a later
run judges the branch (see released.py).
The label is only a request: every PR goes through `pr_rules.evaluate` (same-repo, not draft, mergeable, no
protected path, the PR-level gate jobs green on its head) when it is queued and again right before it lands.
"""
import json
import sys

from . import compat
from . import pr_rules as bot
from botvaerk_forge import ForgeError, ci

from . import plan, releases
from . import wake
from .common import PROVEN, commit_state, dispatch, log_proof, pusher, tested_proof
from .watch import freeze

MOVED = "moved"   # the base branch moved while the group was tested: nothing is landed, the next run starts over


def queue(forge, cfg, dry_run):
    """(PRs ready to test, oldest first; result rows for the PRs that were refused or are not ready yet)."""
    pr_cfg = {"target_branches": [cfg["base"]], "required_checks": cfg["pr_checks"],
              "protected_paths": cfg["protected_paths"],
              "land_protected": cfg.get("land_protected", False),
              "protected_required_checks": cfg.get("protected_required_checks", []), "accept_dispatch_runs": True, "sleep": cfg["sleep"],
              "allow_trunk": True}
    listed = [p for p in forge.list_prs("open", base=cfg["base"])
              if bot.LABEL in {lb["name"] for lb in p.get("labels") or []}]
    ready, rows = [], []
    for p in plan.queue_order(listed):
        pr = forge.get_pr(p["number"])
        decision, reasons = bot.evaluate(forge, pr, pr_cfg)
        if pr.get("_sync_exempt"):   # a sync PR skips the protected-path rule, so it is never tested-merged
            decision, reasons = "refuse", ["a main sync PR is not merged by the tested-merge queue"]
        if decision == "refuse" and not dry_run:
            bot.refuse(forge, pr, reasons)
        if decision == "merge":
            ready.append(pr)
        else:
            rows.append({"pr": pr["number"], "decision": decision, "reasons": reasons})
    return ready, rows


def merge_message(pr, numbers):
    """GitHub's own message of a PR merge commit (watch's revert_target matches it) plus the group trailer. The title is
    kept on one line: plan.group_numbers reads this exact shape."""
    head = pr["head"]
    title = " ".join((pr.get("title") or "").splitlines())
    return (f"Merge pull request #{pr['number']} from {head['repo']['full_name'].split('/')[0]}/{head['ref']}\n\n"
            f"{title}\n\nMerge-group: {','.join(str(n) for n in numbers)}")


def github_message(err):
    """GitHub's own words from a ForgeError: the `message` of a JSON error body, else the text as it is."""
    try:
        return json.loads(err.message)["message"]
    except (ValueError, TypeError, KeyError):   # plain text (the `gh` client), or a body cut off by the client
        return err.message


def build(forge, cfg, group, name, base_sha, strict=False):
    """Put the PR merge commits of the group on the new branch `name` at `base_sha`: (tip, None), or (None, reasons) when
    it cannot be tested. `strict`: every PR must add a merge commit (released.py verifies one per PR)."""
    numbers = [p["number"] for p in group]
    tip = base_sha
    for pr in group:
        try:
            made = forge.merge_branch(name, pr["head"]["sha"], merge_message(pr, numbers))
        except ForgeError as e:
            if e.status != 409:
                raise
            return None, [f"#{pr['number']} conflicts with {bot.code(cfg['base'])} (merged on top of the queue); "
                          f"GitHub answered 409: {bot.code(github_message(e), 200)}"]
        if strict and not made.get("sha"):
            return None, [f"#{pr['number']} adds nothing to " + bot.code(cfg["base"])]
        tip = made.get("sha") or tip
    if tip == base_sha:
        return None, ["the PRs add nothing to " + bot.code(cfg["base"])]
    return tip, None


def red_reasons(st):
    return [f"required check {bot.code(n)} failed on the merged result" for n in st["failed"]] or st["reasons"]


def timed_out(cfg):
    return [f"the checks did not finish within {cfg['timeout_minutes']} minutes"]


def test_group(forge, cfg, group):
    """Build the temp branch (the PR merge commits on the current base), run the checks on it and, if they are green,
    land it before the branch is deleted. Returns (state, reasons, landed): landed is MOVED or the PR numbers."""
    releases.check(forge, cfg)
    base_sha = forge.branch_sha(cfg["base"])
    numbers = [p["number"] for p in group]
    name = cfg["test_prefix"] + "-".join(str(n) for n in numbers)
    forge.create_branch(name, base_sha)
    try:
        tip, problem = build(forge, cfg, group, name, base_sha)
        if problem:
            return plan.RED, problem, []
        dispatch(forge, cfg, name)
        deadline = cfg["clock"]() + cfg["timeout_minutes"] * 60
        while True:
            st = commit_state(forge, tip, name, cfg["tested_checks"])
            if st["state"] == plan.GREEN:
                return st["state"], [], land(forge, cfg, group, base_sha, tip)
            if st["state"] != plan.WAIT:
                return st["state"], red_reasons(st), []
            if cfg["clock"]() > deadline:
                return plan.RED, timed_out(cfg), []
            cfg["sleep"](cfg["poll_seconds"])
    finally:
        forge.delete_branch(name)


class LandError(Exception):
    """The ref update failed in a way that is not "base moved"; nothing was landed."""


def wait_merged(forge, cfg, number, seconds=60, step=5):
    """GitHub marks PRs merged asynchronously after a ref update: poll for up to `seconds` (cfg["sleep"]) before giving up."""
    pr = forge.get_pr(number)
    for _ in range(seconds // step):
        if pr.get("merged"):
            break
        cfg["sleep"](step)
        pr = forge.get_pr(number)
    return pr


def close_issues(forge, cfg, pr):
    """A ref update closes no issues named in the PR body (GitHub processes closing keywords only on a PR merge into the
    default branch), so the landing closes them here. Only warns on failure: the PR is already landed."""
    bot.close_linked_issues(forge, pr, cfg["base"])


def land(forge, cfg, group, tested_base, tip):
    """Advance base to the tested tip: the landed commit is exactly the one the checks ran on. Every PR is re-checked
    first and if one fails nothing lands (the group was tested as a whole; the next run starts over). The ref update
    is not forced and fails when base moved since `tested_base` (MOVED). Then every PR that GitHub did not mark as
    merged by itself is commented and closed. Returns the PR numbers landed, or MOVED."""
    pr_cfg = {"target_branches": [cfg["base"]], "required_checks": cfg["pr_checks"],
              "protected_paths": cfg["protected_paths"],
              "land_protected": cfg.get("land_protected", False),
              "protected_required_checks": cfg.get("protected_required_checks", []), "accept_dispatch_runs": True, "sleep": cfg["sleep"],
              "allow_trunk": True}
    for pr in group:
        fresh = forge.get_pr(pr["number"])
        decision, _ = bot.evaluate(forge, fresh, pr_cfg)
        if decision != "merge" or fresh["head"]["sha"] != pr["head"]["sha"] or fresh.get("_sync_exempt"):
            return []
    releases.check(forge, cfg)   # last, right before the write: a release may have started during the test
    try:
        pusher(forge, cfg).move_branch(cfg["base"], tip)
    except ForgeError as e:
        if e.status != 422:
            raise
        if forge.branch_sha(cfg["base"]) != tested_base:   # "not a fast forward" because base really moved
            return MOVED
        raise LandError(f"updating {cfg['base']} was refused with HTTP 422 although it did not move since it was read "
                        f"({e}); check that no branch protection or ruleset blocks direct ref updates by {ci.var('token')}")
    for pr in group:
        n = pr["number"]
        fresh = wait_merged(forge, cfg, n)
        if fresh.get("merged"):
            close_issues(forge, cfg, fresh)
            continue
        if fresh["head"]["sha"] != pr["head"]["sha"]:   # pushed to after the landing: never close newer work
            body = (f"{bot.code(cfg['base'])} was advanced to {bot.code(tip[:7])} with the head this PR had when it was "
                    "tested, but the PR has new commits since and was left open. Owner: look at it.")
            forge.add_comment(n, body + bot.FOOTER)
            continue
        forge.add_comment(n, f"Merged into {bot.code(cfg['base'])} by the merge bot in {bot.code(tip[:7])}, the commit the "
                             "checks ran on. GitHub did not mark the PR as merged, so the bot closes it." + bot.FOOTER)
        forge.close_pr(n)
        close_issues(forge, cfg, fresh)
    return [pr["number"] for pr in group]


def landed_rows(forge, cfg, landed, rows):
    """Result rows of a landing, then the watched checks on base, unless its group test already proves the new head."""
    rows += [{"pr": n, "decision": "merged", "reasons": []} for n in landed]
    if landed:   # a merge made with the Actions token starts no push run: the bot dispatches the watched checks
        head, verdict, why = tested_proof(forge, cfg)
        log_proof(cfg, head, verdict, why)
        if verdict == PROVEN:
            return
        try:
            dispatch(forge, cfg, cfg["base"])
        except ForgeError as e:
            print(f"warning: merged, but dispatching the checks on {cfg['base']} failed: {bot.code(e)}", file=sys.stderr)


def refuse_red(forge, cfg, pr, reasons, rows):
    bot.refuse(forge, pr, [f"the merged result with {bot.code(cfg['base'])} failed its checks:"] + reasons)
    rows.append({"pr": pr["number"], "decision": "refuse", "reasons": reasons})


def process(forge, cfg, group, rows):
    """Test a group; on red split it. Appends one result row per PR it decided. Returns True if the base moved."""
    try:
        state, reasons, landed = test_group(forge, cfg, group)
    except LandError as e:
        print(f"error: {e}", file=sys.stderr)
        rows += [{"pr": pr["number"], "decision": "error", "reasons": [str(e)]} for pr in group]
        return True
    if state == plan.GREEN:
        if landed == MOVED:
            return True
        landed_rows(forge, cfg, landed, rows)
        return False
    halves = plan.split(group)
    if not halves:
        refuse_red(forge, cfg, group[0], reasons, rows)
        return False
    return any(process(forge, cfg, half, rows) for half in halves)


def admit(cfg, frozen, ready, rows):
    """The PRs that may land now: all of them, or while base is frozen none, except (when base is red and cannot be
    reverted) the PRs with the unblock label. A `wait` row says why the others stay."""
    if not frozen:
        return ready
    keep = [p for p in ready if frozen["unblock"] and compat.labels(cfg["unblock_label"]) & {lb["name"] for lb in p.get("labels") or []}]
    if len(keep) < len(ready) or not ready:
        rows.append({"decision": "wait", "reasons": [frozen["reason"]]})
    return keep


def admit_and_mark(forge, cfg, frozen, ready, rows, dry_run):
    """`admit`, and leave the marker the watch wakes the queue by when a ready PR is held back (see wake.py, #418)."""
    keep = admit(cfg, frozen, ready, rows)
    held = len(keep) < len(ready)
    if not dry_run and (held or not frozen):
        wake.mark(forge, cfg, held)
    return keep


def run(forge, cfg, dry_run):
    """One pass over the queue. Returns result rows (one per PR decided, or one `wait` row while base is frozen or a
    release run is in progress)."""
    frozen = freeze(forge, cfg)   # red or still being checked: land nothing (see watch.freeze)
    ready, rows = queue(forge, cfg, dry_run)
    try:
        if ready or cfg["release_workflows"] and forge.list_branches(cfg["test_prefix"]):
            releases.check(forge, cfg)   # also holds the repair PR: it moves base like any other landing
        return _pass(forge, cfg, frozen, ready, rows, dry_run)
    except releases.ReleaseHold as e:
        print(f"releases go first: {e}; no group is started or landed, also no {cfg['unblock_label']} repair",
              file=sys.stderr)
        rows.append({"decision": "wait", "reasons": [str(e)]})
        if not dry_run:
            wake.mark_release(forge, cfg)
        return rows


def _pass(forge, cfg, frozen, ready, rows, dry_run):
    if cfg["wait"] == "release" and not dry_run:
        from . import released   # here: released.py imports from this module
        return released.run(forge, cfg, frozen, ready, rows)
    ready = admit_and_mark(forge, cfg, frozen, ready, rows, dry_run)
    if dry_run:
        return rows + [{"pr": p["number"], "decision": "merge", "reasons": [], "dry_run": True} for p in ready]
    for name in forge.list_branches(cfg["test_prefix"]):   # left by a crashed run
        forge.delete_branch(name)
    while ready:
        before = len(rows)
        if process(forge, cfg, plan.take_group(ready, cfg["group_size"]), rows) or len(rows) == before:
            break   # the base moved, or nothing was decided: the next run starts over
        ready, _ = queue(forge, cfg, dry_run)
        if ready:   # the landing is checked before the next one
            ready = admit_and_mark(forge, cfg, freeze(forge, cfg, strict=True), ready, rows, dry_run)
    return rows


def main(forge, cfg, dry_run):
    try:
        rows = run(forge, cfg, dry_run)
    except Exception as e:  # report, exit 1
        print(f"error: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    for r in rows:
        print(json.dumps(r))
    return 1 if any(r.get("decision") == "error" for r in rows) else 0
