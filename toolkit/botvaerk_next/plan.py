"""Decision logic of the `next` flow as pure functions: no network, no clock. Standard library only.

The IO scripts (`next_bot`, `next_watch`, `next_sync`) read the facts from the GitHub API and only act on what these
functions return, so every rule here has a unit test that runs offline.
"""
import re

GREEN, WAIT, RED = "green", "wait", "red"   # outcome of a set of required checks on one commit


def queue_order(prs):
    """Oldest PR first: by creation time, then by number. The label is only a request, so callers pass PRs they
    already verified."""
    return sorted(prs, key=lambda p: (p.get("created_at") or "", p["number"]))


def take_group(queue, size):
    """The next group to test: the first `size` PRs (at least 1) of an ordered queue."""
    return list(queue[:max(1, int(size))])


def split(group):
    """Halves of a failed group (first half is the smaller one); a single PR cannot be split (returns [])."""
    if len(group) < 2:
        return []
    mid = len(group) // 2
    return [group[:mid], group[mid:]]


def parse_flakes(text):
    """Known-flake list: one exact job name per line, `#` starts a comment, blank lines ignored."""
    names = (line.split("#", 1)[0].strip() for line in (text or "").splitlines())
    return {n for n in names if n}


def watch_decision(state, run_attempt, failed, flakes):
    """What to do about `next` after a merge. `state` is green|wait|red for the required checks on next's head,
    `run_attempt` the highest attempt of the failed runs (1 = never re-run), `failed` the failed job names.

    ok      green, nothing to do      wait    checks still running
    rerun   red for the first time: run the failed jobs once more
    flake   red after the re-run, but every failed job is on the known-flake list: report, never revert
    revert  red after the re-run with at least one job that is not a known flake
    """
    if state == GREEN:
        return "ok"
    if state == WAIT:
        return "wait"
    if run_attempt < 2:
        return "rerun"
    if failed and all(name in flakes for name in failed):
        return "flake"
    return "revert"


MERGE_MESSAGE = re.compile(r"^Merge pull request #(\d+) from ")


def revert_target(commit):
    """(pr_number, reason). Only a pull request merge commit may be reverted: exactly two parents and GitHub's merge
    message. Anything else on top of next (a person's push, an earlier revert) returns pr_number None and a reason:
    the bot reports and stops instead of guessing."""
    m = MERGE_MESSAGE.match((commit.get("commit") or {}).get("message") or "")
    if not m or len(commit.get("parents") or []) != 2:
        return None, "the head of next is not a pull request merge commit"
    return int(m.group(1)), ""


def is_sync_merge(commit, default, base):
    """The merge commit `sync_main` makes: its own message and two parents (previous base head, a commit of main)."""
    msg = (commit.get("commit") or {}).get("message") or ""
    return msg.split("\n", 1)[0] == f"Merge {default} into {base}" and len(commit.get("parents") or []) == 2


def is_revert_commit(commit):
    """The commit the watch makes (`Revert #N, #M`): one parent."""
    msg = (commit.get("commit") or {}).get("message") or ""
    return msg.startswith("Revert #") and len(commit.get("parents") or []) == 1


def untouched_since(before, merged, now):
    """(restore, touched) for three {path: (mode, sha)} maps of a PR merge's first parent, the merge and the current
    head. restore: paths the merge changed. touched: those of them whose head version is no longer the merge's."""
    restore = sorted(p for p in before.keys() | merged.keys() if before.get(p) != merged.get(p))
    return restore, [p for p in restore if now.get(p) != merged.get(p)]


SUBMODULE = "160000"


def entry_type(mode):
    """Tree entry type for a file mode: a submodule is a `commit` entry, everything else (also symlinks) a blob."""
    return "commit" if mode == SUBMODULE else "blob"


def unsafe_restore(before, merged, now):
    """Why putting back the files a merge changed cannot be written safely, or "". The git data API may refuse a tree
    that changes a submodule entry, or that turns a file into a directory (or back) at one path."""
    restore = [p for p in before.keys() | merged.keys() if before.get(p) != merged.get(p)]
    paths = before.keys() | merged.keys() | now.keys()
    subs = sorted(p for p in restore if SUBMODULE in {v[0] for v in (before.get(p), merged.get(p), now.get(p)) if v})
    if subs:
        return "the merge changed a submodule entry (" + ", ".join(subs[:5]) + ")"
    clash = sorted(p for p in restore if any(q.startswith(p + "/") for q in paths)
                   or any(p.startswith(q + "/") for q in paths))
    if clash:
        return "the merge turned a file into a directory or back (" + ", ".join(clash[:5]) + ")"
    return ""


GROUP_TRAILER = re.compile(r"^Next-group: ([\d,]+)$", re.M)


def group_numbers(commit):
    """PR numbers tested and landed together with this PR merge commit (its `Next-group:` trailer, oldest first);
    just the PR itself for a merge without the trailer."""
    m = GROUP_TRAILER.search((commit.get("commit") or {}).get("message") or "")
    return [int(n) for n in m[1].split(",")] if m else []


def sync_decision(compare_status):
    """compare is `next...main`. merge: main has commits next lacks (ahead or diverged); none: next already contains
    main (identical or behind); anything else is reported."""
    return {"ahead": "merge", "diverged": "merge", "identical": "none", "behind": "none"}.get(compare_status, "report")
