"""Tested-merge queue: land `merge:ready` PRs on the integration branch only after their merged result passed.

For each group of PRs (oldest first) the bot builds the temporary branch `<base>-test/<numbers>` (`next-test/` for `next`) = current base + the PR
heads (merge commits, no force push), dispatches the check workflows on it and reads the required jobs. Green: every PR
lands as exactly that tested tip (the base ref is advanced to it, never forced). Red: the group is split into halves; a single red PR is refused with a comment.
The label is only a request: every PR goes through `botvaerk_merge_bot.evaluate` (same-repo, not draft, mergeable, no
protected path, the PR-level gate jobs green on its head) when it is queued and again right before it lands. Each run first syncs main into the base (sync_main), so a newer queue run that replaces
a waiting sync run in the shared concurrency group loses nothing; on a sync conflict nothing lands.
"""
import json
import sys

import botvaerk_merge_bot as bot
from botvaerk_forge import ForgeError

from . import plan
from . import sync_main
from . import wake
from .common import commit_state, dispatch, pusher
from .watch import freeze

MOVED = "moved"   # the base branch moved while the group was tested: nothing is landed, the next run starts over


def queue(forge, cfg, dry_run):
    """(PRs ready to test, oldest first; result rows for the PRs that were refused or are not ready yet)."""
    pr_cfg = {"target_branches": [cfg["base"]], "required_checks": cfg["pr_checks"],
              "protected_paths": cfg["protected_paths"],
              "land_protected": cfg.get("land_protected", False),
              "protected_required_checks": cfg.get("protected_required_checks", []), "accept_dispatch_runs": True, "sleep": cfg["sleep"],
              "allow_trunk": cfg["trunk"]}
    listed = [p for p in forge.list_prs("open", base=cfg["base"])
              if bot.LABEL in {lb["name"] for lb in p.get("labels") or []}]
    ready, rows = [], []
    for p in plan.queue_order(listed):
        pr = forge.get_pr(p["number"])
        decision, reasons = bot.evaluate(forge, pr, pr_cfg)
        if pr.get("_sync_exempt"):   # a sync PR is not a feature PR and is never tested-merged
            decision, reasons = "refuse", ["a main sync PR is not merged by the tested-merge queue"]
        if decision == "refuse" and not dry_run:
            bot.refuse(forge, pr, reasons)
        if decision == "merge":
            ready.append(pr)
        else:
            rows.append({"pr": pr["number"], "decision": decision, "reasons": reasons})
    return ready, rows


FROZEN = "frozen"   # decision of a queue run that lands nothing because the release PR is ready for review


def release_pr(forge, cfg):
    """The open, non-draft release PR (head = base, same repo, base = the default branch), or None. One GET.
    `freeze_while_release_pr_ready: false` skips the look-up. The PR object carries the default branch itself."""
    if cfg["trunk"] or not cfg["freeze_while_release_pr_ready"]:   # trunk mode: no release PR, nothing to freeze for
        return None
    owner = forge.repo.split("/")[0]
    for pr in forge.list_prs("open", head=f"{owner}:{cfg['base']}"):
        base = pr.get("base") or {}
        if (pr.get("head") or {}).get("ref") == cfg["base"] and not pr.get("draft") \
                and (pr.get("head", {}).get("repo") or {}).get("full_name") == forge.repo \
                and base.get("ref") == (base.get("repo") or {}).get("default_branch"):
            return pr
    return None


def frozen_row(pr):
    return {"pr": pr["number"], "decision": FROZEN, "reasons": [
        f"release PR #{pr['number']} is ready for review: nothing lands on next until it is merged or back to draft"]}


def merge_message(pr, numbers):
    """GitHub's own message of a PR merge commit (watch's revert_target matches it) plus the group trailer."""
    head = pr["head"]
    return (f"Merge pull request #{pr['number']} from {head['repo']['full_name'].split('/')[0]}/{head['ref']}\n\n"
            f"{pr.get('title') or ''}\n\nNext-group: {','.join(str(n) for n in numbers)}")


def test_group(forge, cfg, group):
    """Build the temp branch (the PR merge commits on the current base), run the checks on it and, if they are green,
    land it before the branch is deleted. Returns (state, reasons, landed): landed is MOVED or the PR numbers."""
    base_sha = forge.branch_sha(cfg["base"])
    numbers = [p["number"] for p in group]
    name = cfg["test_prefix"] + "-".join(str(n) for n in numbers)
    forge.create_branch(name, base_sha)
    try:
        tip = base_sha
        for pr in group:
            try:
                made = forge.merge_branch(name, pr["head"]["sha"], merge_message(pr, numbers))
            except ForgeError as e:
                if e.status != 409:
                    raise
                return plan.RED, [f"#{pr['number']} conflicts with {bot.code(cfg['base'])} (merged on top of the queue)"], []
            tip = made.get("sha") or tip
        if tip == base_sha:
            return plan.RED, ["the PRs add nothing to " + bot.code(cfg["base"])], []
        dispatch(forge, cfg, name)
        deadline = cfg["clock"]() + cfg["timeout_minutes"] * 60
        while True:
            st = commit_state(forge, tip, name, cfg["tested_checks"])
            if st["state"] == plan.GREEN:
                return st["state"], [], land(forge, cfg, group, base_sha, tip)
            if st["state"] != plan.WAIT:
                return st["state"], [f"required check {bot.code(n)} failed on the merged result" for n in st["failed"]] \
                    or st["reasons"], []
            if cfg["clock"]() > deadline:
                return plan.RED, [f"the checks did not finish within {cfg['timeout_minutes']} minutes"], []
            cfg["sleep"](cfg["poll_seconds"])
    finally:
        forge.delete_branch(name)


class ReleaseFrozen(Exception):
    """The release PR became ready for review while the group was tested: nothing is landed, the PRs keep their labels."""

    def __init__(self, release):
        super().__init__(f"release PR #{release['number']} is ready for review")
        self.release = release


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
    default branch), so a trunk landing closes them here. Only warns on failure: the PR is already landed."""
    if cfg["trunk"]:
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
              "allow_trunk": cfg["trunk"]}
    for pr in group:
        fresh = forge.get_pr(pr["number"])
        decision, _ = bot.evaluate(forge, fresh, pr_cfg)
        if decision != "merge" or fresh["head"]["sha"] != pr["head"]["sha"] or fresh.get("_sync_exempt"):
            return []
    release = release_pr(forge, cfg)   # the last look before the ref write: a group can wait minutes for its checks
    if release:
        raise ReleaseFrozen(release)
    try:
        pusher(forge, cfg).move_branch(cfg["base"], tip)
    except ForgeError as e:
        if e.status != 422:
            raise
        if forge.branch_sha(cfg["base"]) != tested_base:   # "not a fast forward" because base really moved
            return MOVED
        raise LandError(f"updating {cfg['base']} was refused with HTTP 422 although it did not move since it was read "
                        f"({e}); check that no branch protection or ruleset blocks direct ref updates by GITHUB_TOKEN")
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


def process(forge, cfg, group, rows):
    """Test a group; on red split it. Appends one result row per PR it decided. Returns True if the base moved."""
    try:
        state, reasons, landed = test_group(forge, cfg, group)
    except ReleaseFrozen as e:
        rows.append(frozen_row(e.release))
        return True
    except LandError as e:
        print(f"error: {e}", file=sys.stderr)
        rows += [{"pr": pr["number"], "decision": "error", "reasons": [str(e)]} for pr in group]
        return True
    if state == plan.GREEN:
        if landed == MOVED:
            return True
        rows += [{"pr": n, "decision": "merged", "reasons": []} for n in landed]
        if landed:   # a merge made with the Actions token starts no push run: the bot dispatches the watched checks
            try:
                dispatch(forge, cfg, cfg["base"])
            except ForgeError as e:
                print(f"warning: merged, but dispatching the checks on {cfg['base']} failed: {bot.code(e)}", file=sys.stderr)
        return False
    halves = plan.split(group)
    if not halves:
        pr = group[0]
        bot.refuse(forge, pr, [f"the merged result with {bot.code(cfg['base'])} failed its checks:"] + reasons)
        rows.append({"pr": pr["number"], "decision": "refuse", "reasons": reasons})
        return False
    return any(process(forge, cfg, half, rows) for half in halves)


def admit(cfg, frozen, ready, rows):
    """The PRs that may land now: all of them, or while base is frozen none, except (when base is red and cannot be
    reverted) the PRs with the unblock label. A `wait` row says why the others stay."""
    if not frozen:
        return ready
    keep = [p for p in ready if frozen["unblock"] and cfg["unblock_label"] in {lb["name"] for lb in p.get("labels") or []}]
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
    """One pass over the queue. Returns result rows (one per PR decided, or one `wait` row while base is frozen)."""
    release = release_pr(forge, cfg)   # one GET, before anything is tested or landed
    frozen = freeze(forge, cfg)   # red or still being checked: land nothing, sync nothing (see watch.freeze)
    if not frozen and not cfg["trunk"]:   # trunk: nothing to sync. First: a waiting sync run can be replaced by a newer queue run
        synced = sync_main.run(forge, cfg, dry_run, check_freeze=False)
        if synced["decision"] in ("report", "conflict"):
            return [synced]   # base cannot take main: land nothing on top of it
    if release:
        # Only the landing of PRs is frozen. The sync above still ran on purpose: main must reach base (a release needs it,
        # and a replaced waiting sync run must lose nothing) even if that changes the release PR. The watch (revert) is
        # a different action and never reads this freeze: a revert keeps base green.
        return [frozen_row(release)]
    ready, rows = queue(forge, cfg, dry_run)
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
    return 1 if any(r.get("decision") in ("report", "conflict", "error") for r in rows) else 0
