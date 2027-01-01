"""Decision logic of the merge bot (queue and watch) as pure functions: no network, no clock. Standard library only.

The IO scripts (`tested_merge`, `watch`) read the facts from the GitHub API and only act on what these
functions return, so every rule here has a unit test that runs offline.
"""
import re

from . import compat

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
    """What to do about the base branch after a merge. `state` is green|wait|red for the required checks on its head,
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
    message. Anything else on top of the base branch (a person's push, an earlier revert) returns pr_number None and a reason:
    the bot reports and stops instead of guessing."""
    m = MERGE_MESSAGE.match((commit.get("commit") or {}).get("message") or "")
    if not m or len(commit.get("parents") or []) != 2:
        return None, "the head of the base branch is not a pull request merge commit"
    return int(m.group(1)), ""


def is_revert_commit(commit):
    """The commit the watch makes (`Revert #N, #M`): one parent."""
    msg = (commit.get("commit") or {}).get("message") or ""
    return msg.startswith("Revert #") and len(commit.get("parents") or []) == 1


GROUP_TRAILER = re.compile(r"Merge-group: (\d+(?:,\d+)*)")


def group_numbers(commit):
    """PR numbers tested and landed together with this PR merge commit, oldest first, else [].

    The group is read only from the line the bot itself wrote: the message must have the bot's whole shape (the merge
    line with #N, one title line, then `Merge-group:` as the last line, with N in it; blank lines do not count), and a
    GitHub author of the commit, when known, must be a bot."""
    login = (commit.get("author") or {}).get("login")
    message = compat.current((commit.get("commit") or {}).get("message"))
    lines = [line.rstrip() for line in message.splitlines() if line.strip()]
    if len(lines) != 3 or (login and not login.endswith("[bot]")):
        return []
    merge, trailer = MERGE_MESSAGE.match(lines[0]), GROUP_TRAILER.fullmatch(lines[2])
    numbers = [int(n) for n in trailer[1].split(",")] if trailer else []
    return numbers if merge and int(merge[1]) in numbers else []
