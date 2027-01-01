"""`wait: release`: the queue ends its run after dispatching the checks; a later run judges the test branch it finds.

All state is in the branch `<base>-test/<numbers>.t<unix time it was built>`. Anyone with write access can push to it or
make one up, so nothing is judged by its name: before a verdict the tip must be exactly what the bot would build (one
merge per labelled PR on the current base, second parent = that PR's head, the bot's message, and every tree equal to a
fresh server-side rebuild on a scratch branch), else the branch is deleted. Check results count only from the runs the bot
dispatched (`commit_state`). Every step can be repeated: a second run finds the branch gone or the PRs landed.

green: land exactly the tested commit. red, or checks running longer than `timeout_minutes`: refuse a single PR; of a
group, test the first half next. A group only shrinks until something lands or is refused, so the queue converges.
A branch that is that old and lacks checks no run was ever started for (the run that built it was killed) is built
again instead, once (`.again` in its name): only if they are missing again does it count as red.
A dispatch that fails with an error deletes the branch and fails the run; no PR is refused for it.
One test at a time.
"""
import re
import sys

from . import pr_rules as bot
from botvaerk_forge import ForgeError

from . import compat, plan, releases
from .common import age_minutes, commit_state, dispatch
from .tested_merge import (MOVED, LandError, admit_and_mark, build, land, landed_rows, merge_message, queue,
                           red_reasons, refuse_red, timed_out)
from .watch import freeze

AGAIN = ".again"
NAME_RE = re.compile(r"(\d{1,9}(?:-\d{1,9})*)\.t(\d{1,12})(?:\.again)?")
GRACE_MINUTES = 5   # a dispatched run needs a moment to be listed: only after this is a missing run dispatched again
DROPPED, MOVED_ON, WAITING, LANDED, REFUSED = "dropped", "moved", "waiting", "landed", "refused"


class Again(list):
    """A group to build once more, because no check run was started on its last branch."""


def drop(forge, name, why=""):
    """Delete a branch; one that is already gone (another run) is fine."""
    if why:
        print(f"dropping {name}: {why}", file=sys.stderr)
    try:
        forge.delete_branch(name)
    except ForgeError as e:
        if e.status not in (404, 422):
            raise


def age(cfg, stamp):
    return (cfg["now"]().timestamp() - stamp) / 60


def candidates(forge, cfg):
    """The test branches that have the bot's name form, as (name, numbers, stamp); the others are deleted. The one with
    bot runs on its tip first (a made-up branch has none), then the oldest."""
    found = []
    for name in forge.list_branches(cfg["test_prefix"]):
        m = NAME_RE.fullmatch(name[len(cfg["test_prefix"]):])
        numbers = [int(n) for n in m[1].split("-")] if m else []
        if not m or len(set(numbers)) != len(numbers) or age(cfg, int(m[2])) < -GRACE_MINUTES:
            drop(forge, name, "not a test branch of this bot")
            continue
        found.append((name, numbers, int(m[2])))
    if len(found) > 1:
        found.sort(key=lambda c: (not commit_state(forge, forge.branch_sha(c[0]), c[0], cfg["tested_checks"])["seen"],
                                  c[2], c[0]))
    return found


def message_lines(text):
    return [line.rstrip() for line in (text or "").splitlines() if line.strip()]


def chain_trees(forge, group, base_sha, tip):
    """The tree of each merge, oldest first, when `tip` is the first-parent chain of one merge per PR (in this order) on
    `base_sha` with the bot's messages; else None."""
    numbers, trees, sha = [p["number"] for p in group], [], tip
    for pr in reversed(group):
        try:
            commit = forge.get_commit(sha)
        except ForgeError as e:
            if e.status not in (404, 422):
                raise
            return None
        parents = [p["sha"] for p in commit.get("parents") or []]
        body = commit.get("commit") or {}
        if (len(parents) != 2 or parents[1] != pr["head"]["sha"]
                or message_lines(compat.current(body.get("message"))) != message_lines(merge_message(pr, numbers))):
            return None
        trees.append((body.get("tree") or {}).get("sha"))
        sha = parents[0]
    return trees[::-1] if sha == base_sha and all(trees) else None


def rebuilds(forge, cfg, group, base_sha, tip, trees):
    """True when GitHub, asked to make the same merges again on a scratch branch, gets the same trees."""
    scratch = f"{compat.BRANCH_PREFIX}scratch/{cfg['base']}/{tip[:12]}"
    numbers = [p["number"] for p in group]
    drop(forge, scratch)
    forge.create_branch(scratch, base_sha)
    try:
        for pr, tree in zip(group, trees):
            try:
                made = forge.merge_branch(scratch, pr["head"]["sha"], merge_message(pr, numbers))
            except ForgeError as e:
                if e.status != 409:
                    raise
                return False
            if not made.get("sha") or forge.get_commit(made["sha"])["commit"]["tree"]["sha"] != tree:
                return False
        return True
    finally:
        drop(forge, scratch)


def waiting_row(rows, numbers, why):
    rows.append({"decision": "wait", "prs": numbers, "reasons": [why]})


def start(forge, cfg, group, ready, rows):
    """Build the test branch of the group and dispatch its checks. A group that cannot be built is split, a single PR is
    refused and the next group is taken."""
    while group:
        numbers = [p["number"] for p in group]
        if forge.list_branches(cfg["test_prefix"]):
            return waiting_row(rows, numbers, "another run has just started a test")
        releases.check(forge, cfg)
        base_sha = forge.branch_sha(cfg["base"])
        name = f"{cfg['test_prefix']}{'-'.join(str(n) for n in numbers)}.t{int(cfg['now']().timestamp())}"
        name += AGAIN if isinstance(group, Again) else ""
        try:
            forge.create_branch(name, base_sha)
        except ForgeError as e:
            if e.status != 422 or name not in forge.list_branches(name):
                raise
            return waiting_row(rows, numbers, "another run has just started a test")
        try:
            tip, problem = build(forge, cfg, group, name, base_sha, strict=True)
            if not problem:
                dispatch(forge, cfg, name)
                return waiting_row(rows, numbers, f"testing on {name}, waiting for the checks")
        except Exception:
            drop(forge, name)
            raise
        drop(forge, name)
        halves = plan.split(group)
        if halves:
            group = halves[0]
        else:
            refuse_red(forge, cfg, group[0], problem, rows)
            ready = [p for p in ready if p["number"] != numbers[0]]
            group = plan.take_group(ready, cfg["group_size"])


def resume(forge, cfg, candidate, frozen, ready, rows):
    """Judge one test branch: DROPPED (deleted, nothing learnt), MOVED_ON (deleted, base moved while landing), WAITING
    (stays), LANDED, REFUSED, or the group to test next (red or never checked: the branch is deleted)."""
    name, numbers, stamp = candidate
    try:
        tip = forge.branch_sha(name)
        fresh = [forge.get_pr(n) for n in numbers]
    except ForgeError as e:
        if e.status != 404:
            raise
        drop(forge, name, "the branch or one of its PRs is gone")
        return DROPPED
    base_sha = forge.branch_sha(cfg["base"])
    trees = chain_trees(forge, fresh, base_sha, tip) if len(numbers) <= cfg["group_size"] else None
    if trees is None:
        drop(forge, name, "not the current base plus the current heads of its PRs (base moved, a PR or the branch changed)")
        return DROPPED
    by_number = {p["number"]: p for p in ready}
    group = [by_number[n] for n in numbers if n in by_number]
    old = age(cfg, stamp) > cfg["timeout_minutes"]
    if len(group) < len(numbers):
        later = {r.get("pr") for r in rows if r.get("decision") == "wait"}
        if all(n in by_number or n in later for n in numbers) and not old:
            waiting_row(rows, numbers, f"a PR of {name} is not ready at the moment")
            return WAITING
        drop(forge, name, "a PR of it is no longer asking for a merge")
        return DROPPED
    order = [p["number"] for p in ready if p["number"] in numbers]
    if order != numbers:
        drop(forge, name, "its PRs are not in queue order")
        return DROPPED
    if len(admit_and_mark(forge, cfg, frozen, group, rows, False)) < len(group):
        if frozen["unblock"] and any(compat.labels(cfg["unblock_label"]) & {lb["name"] for lb in p.get("labels") or []} for p in ready):
            drop(forge, name, "the PR that repairs base goes first")
            return DROPPED
        return WAITING
    st = commit_state(forge, tip, name, cfg["tested_checks"], cfg["check_workflows"])
    ran = age_minutes(cfg, st["checks_since"])
    if ran is not None:   # checks dispatched late get their full time too
        old = ran > cfg["timeout_minutes"]
    lost = bool(st["unchecked"]) and age(cfg, stamp) > GRACE_MINUTES
    if st["state"] == plan.WAIT and not old and not lost:
        waiting_row(rows, numbers, f"testing on {name}, waiting for the checks")
        return WAITING
    if not rebuilds(forge, cfg, group, base_sha, tip, trees):
        drop(forge, name, "its content is not what merging these PRs gives")
        return DROPPED
    if st["state"] == plan.WAIT and not old:   # the run that built it ended before the dispatch
        dispatch(forge, {**cfg, "check_workflows": st["unchecked"]}, name)
        waiting_row(rows, numbers, f"dispatched the missing checks on {name}")
        return WAITING
    if st["state"] == plan.GREEN:
        try:
            landed = land(forge, cfg, group, base_sha, tip)
        except LandError as e:
            print(f"error: {e}", file=sys.stderr)
            rows += [{"pr": n, "decision": "error", "reasons": [str(e)]} for n in numbers]
            drop(forge, name)
            return WAITING
        except ForgeError:
            drop(forge, name)   # as with wait: hold, a branch that cannot be landed must not block the queue for ever
            raise
        if landed == MOVED:
            drop(forge, name, "base moved while landing")
            return MOVED_ON
        if not landed:   # a PR failed the re-check: the next run sees why (queue) and keeps or drops the branch
            waiting_row(rows, numbers, f"a PR of {name} failed the check right before landing")
            return WAITING
        drop(forge, name)
        landed_rows(forge, cfg, landed, rows)
        return LANDED
    if st["state"] == plan.RED:
        reasons = red_reasons(st)
    elif not st["unchecked"]:
        reasons = timed_out(cfg)
    elif not name.endswith(AGAIN):   # the run that built it ended before the dispatch: nothing was tested yet
        drop(forge, name, "no check run was started on it: building it again")
        return Again(group)
    else:
        reasons = [f"no check run started within {cfg['timeout_minutes']} minutes, also after building the test branch "
                   "again: look at the check workflows, then set the label again"]
    halves = plan.split(group)
    if halves:
        drop(forge, name, "red: testing the first half of the group")
        return halves[0]
    refuse_red(forge, cfg, group[0], reasons, rows)
    drop(forge, name)
    return REFUSED


def run(forge, cfg, frozen, ready, rows):
    """One short pass: judge the test in flight; when there is none (any more), start the next one. Never waits."""
    left = compat.branches(f"{compat.BRANCH_PREFIX}scratch/{cfg['base']}/")
    for name in [n for prefix in left for n in forge.list_branches(prefix)]:   # left by a killed run
        drop(forge, name)   # safe: the workflow lets only one queue run at a time
    found = candidates(forge, cfg)
    while found:
        outcome = resume(forge, cfg, found.pop(0), frozen, ready, rows)
        if outcome == DROPPED:
            continue
        if outcome == MOVED_ON:
            frozen = freeze(forge, cfg, strict=True)
            continue
        if outcome in (LANDED, REFUSED):
            ready, _ = queue(forge, cfg, False)   # what is left of the queue
            if ready and outcome == LANDED:   # the new head is checked before the next test
                frozen = freeze(forge, cfg, strict=True)
            continue
        for name, _, _ in found:
            drop(forge, name, "a second test branch")
        if outcome != WAITING:
            start(forge, cfg, outcome, ready, rows)
        return rows
    ready = admit_and_mark(forge, cfg, frozen, ready, rows, False)
    if ready:
        start(forge, cfg, plan.take_group(ready, cfg["group_size"]), ready, rows)
    return rows
