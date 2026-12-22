#!/usr/bin/env python3
"""Rules of the reusable "Hotfix" workflow (`.github/workflows/reusable-hotfix.yml`) as pure, testable functions. Stdlib only.

A fix lands on main first (normal PR). The workflow then cherry-picks one PR, or several dependent PRs in the given order, onto the newest
`releases/*` branch, checks the result and lands it there. The workflow holds the API calls; this script holds the decisions.

  prs "985 993"                                            the checked PR list, one line
  workflows "a.yml b.yml"                                  the checked heavy workflow file names, as a JSON list
  plan  --pr-file F [--pr-file F ...] [--release-sha S] [--limit N]
        JSON {prs, hotfix, branch, tip, already, picks, skipped, entries}: one --pr-file per PR, in the order to pick
  pick  PR:SHA [PR:SHA ...]                                cherry-pick in order onto HEAD;
        JSON {result: picked|empty|conflict|error, picked, skipped, failed, files}; exit 1 on conflict/error

Target: the `releases/*` branch whose tip equals `release` (the live branch). The newest of several on that tip wins; none fails closed.
Landed commit: the PR's merge commit, which must be on main's first-parent history (a PR lands as one first-parent commit). If GitHub's
merge_commit_sha is not there, the first-parent commit that merged the PR head is used. A merge commit is picked with `-m 1`, a one-parent
commit (squash) without. A fast-forward of several commits has no single commit to pick: fail.
All or nothing: every PR is checked before the first pick, and the first pick that does not apply stops the run.
Git runs behind an injectable runner (argv list -> (returncode, stdout)), so the tests can use a fake.
It runs by file path (`python3 -I .../hotfix.py`), so it imports nothing from its package.
"""
import argparse
import json
import re
import subprocess
import sys

MAIN_REF = "origin/main"
RELEASE_REF = "origin/release"
HISTORY_LIMIT = 1000
MAX_PRS = 10
SHA_RE = re.compile(r"\A[0-9a-f]{40}\Z")
BRANCH_RE = re.compile(r"\Areleases/(\d{4}-\d{2}-\d{2})(?:-([2-9]|[1-9]\d+))?\Z")  # releases/<date>[-n]
PR_RE = re.compile(r"\A[1-9][0-9]{0,8}\Z")
WORKFLOW_RE = re.compile(r"\A[A-Za-z0-9_][A-Za-z0-9._-]*\.ya?ml\Z")


class HotfixError(Exception):
    """A rule failed: the workflow stops (fails closed) and prints the message."""


def sha_arg(value):
    if not SHA_RE.match(value):
        raise argparse.ArgumentTypeError(f"not a full 40-char lowercase hex sha: {value!r}")
    return value


def pick_arg(value):
    """`PR:SHA` as (pr, sha)."""
    number, _, sha = value.partition(":")
    if not PR_RE.match(number):
        raise argparse.ArgumentTypeError(f"not PR:SHA: {value!r}")
    return int(number), sha_arg(sha)


def parse_prs(text):
    """The PR numbers of a space-separated list, in the given order: digits only, no duplicates, 1 to MAX_PRS."""
    words = text.split()
    if not words:
        raise HotfixError("no PR number given")
    if len(words) > MAX_PRS:
        raise HotfixError(f"{len(words)} PRs given, at most {MAX_PRS} in one hotfix")
    for w in words:
        if not PR_RE.match(w):
            raise HotfixError(f"not a PR number: {w!r} (digits only, separated by spaces)")
        if words.count(w) > 1:
            raise HotfixError(f"PR #{w} is listed twice")
    return [int(w) for w in words]


def parse_workflows(text):
    """The heavy workflow file names. An empty list is refused: nothing lands unchecked."""
    words = text.split()
    if not words:
        raise HotfixError("no heavy workflow given: a hotfix never lands unchecked")
    for w in words:
        if not WORKFLOW_RE.match(w):
            raise HotfixError(f"not a workflow file name: {w!r}")
    return list(dict.fromkeys(words))


def hotfix_branch(numbers):
    """hotfix/<n> for one PR, hotfix/<first>-<last> (in the given order) for several."""
    return f"hotfix/{numbers[0]}" if len(numbers) == 1 else f"hotfix/{numbers[0]}-{numbers[-1]}"


def default_runner(argv):
    p = subprocess.run(argv, capture_output=True, text=True, check=False)
    return p.returncode, p.stdout


def _newest_key(name):
    """(date, suffix) of a releases/* name: releases/2026-12-21-2 is newer than releases/2026-12-21."""
    m = BRANCH_RE.match(name)
    return m.group(1), int(m.group(2) or 1)


def pick_target(release_sha, branch_tips):
    """(branch, tip) of the newest releases/* branch (by date, then numeric suffix) whose tip is the commit `release` points at. A cut with
    nothing to merge leaves an older branch on the same tip: the newest wins. None on the pointer fails closed. name (optionally `origin/`) -> sha."""
    if not isinstance(release_sha, str) or not SHA_RE.match(release_sha):
        raise HotfixError(f"the release pointer is not a full sha: {release_sha!r}")
    live = sorted((b.removeprefix("origin/") for b, sha in branch_tips.items()
                   if BRANCH_RE.match(b.removeprefix("origin/")) and sha == release_sha), key=_newest_key)
    if not live:
        raise HotfixError(f"no releases/* branch is on the release pointer {release_sha}: nothing to hotfix (cut first, or the owner moves it)")
    return live[-1], release_sha


def landed_commit(pr, history):
    """(sha, parents) of the commit that landed PR `pr` (the REST pulls object) on main. history: [(sha, [parents])], main's first-parent
    commits, newest first. Fails unless the PR is merged into main and its commit is on that history."""
    number = pr.get("number")
    if not pr.get("merged"):
        raise HotfixError(f"PR #{number} is not merged")
    if (pr.get("base") or {}).get("ref") != "main":
        raise HotfixError(f"PR #{number} was not merged into main")
    by_sha = dict(history)
    head = (pr.get("head") or {}).get("sha")
    sha = pr.get("merge_commit_sha")
    if sha not in by_sha:   # a fast-forward by the bot: GitHub may record another commit; look for the one that merged the PR head
        found = [s for s, parents in history if head and head in parents[1:]]
        if not found:
            raise HotfixError(f"the merge commit of PR #{number} ({sha}) is not on main's first-parent history (last {len(history)} commits)")
        sha = found[0]
    parents = by_sha[sha]
    if len(parents) not in (1, 2):
        raise HotfixError(f"PR #{number}: {sha} has {len(parents)} parents: cannot pick it")
    if sha == head and (pr.get("commits") or 1) > 1:
        raise HotfixError(f"PR #{number} was fast-forwarded as {pr['commits']} commits: there is no single commit to cherry-pick")
    return sha, parents


def pick_flags(parents):
    """`-m 1 -x` for a merge commit, `-x` for a one-parent (squash) commit; -x records where the pick came from."""
    if len(parents) == 2:
        return ["-m", "1", "-x"]
    if len(parents) == 1:
        return ["-x"]
    raise HotfixError(f"{len(parents)} parents: cannot pick")


def already_in(sha, tip, runner=default_runner):
    """True when the landed commit is already an ancestor of the target tip (a cut that came after the fix holds it)."""
    return runner(["git", "merge-base", "--is-ancestor", sha, tip])[0] == 0


def classify_pick(rc, unmerged, staged, started):
    """After `git cherry-pick`: rc 0 -> picked. Failed with unmerged files -> conflict. Failed with the pick started (CHERRY_PICK_HEAD), nothing
    unmerged and nothing staged -> the change is already there (empty pick). Anything else is an error, also a pick git refused to start."""
    if rc == 0:
        return "picked"
    if unmerged:
        return "conflict"
    return "empty" if started and not staged else "error"


def run_pick(sha, runner=default_runner):
    """Cherry-pick one commit onto HEAD. A pick that does not apply is aborted, so HEAD stays where it was."""
    rc, out = runner(["git", "rev-list", "--parents", "-n", "1", sha])
    parts = out.split()
    if rc != 0 or not parts or parts[0] != sha:
        raise HotfixError(f"cannot read the parents of {sha}")
    rc, _ = runner(["git", "cherry-pick", *pick_flags(parts[1:]), sha])
    unmerged = staged = started = False
    files = []
    if rc != 0:
        files = runner(["git", "diff", "--name-only", "--diff-filter=U"])[1].split()
        unmerged = bool(files)
        staged = runner(["git", "diff", "--cached", "--quiet"])[0] != 0
        started = runner(["git", "rev-parse", "-q", "--verify", "CHERRY_PICK_HEAD"])[0] == 0
    result = classify_pick(rc, unmerged, staged, started)
    if result != "picked":
        runner(["git", "cherry-pick", "--abort"])   # leave the checkout clean; nothing is resolved here
    return {"result": result, "files": files}


def run_picks(picks, runner=default_runner):
    """Cherry-pick [(pr, sha)] in order onto HEAD. An empty pick is skipped; the first conflict or error stops and names its PR."""
    picked, skipped = [], []
    for number, sha in picks:
        try:
            one = run_pick(sha, runner)
        except HotfixError as e:
            print(f"hotfix: PR #{number}: {e}", file=sys.stderr)
            one = {"result": "error", "files": []}
        if one["result"] not in ("picked", "empty"):
            return {"result": one["result"], "picked": picked, "skipped": skipped, "failed": number, "files": one["files"]}
        (picked if one["result"] == "picked" else skipped).append(number)
    return {"result": "picked" if picked else "empty", "picked": picked, "skipped": skipped, "failed": None, "files": []}


def _history(runner, limit):
    rc, out = runner(["git", "rev-list", "--first-parent", "--parents", "-n", str(limit), MAIN_REF])
    if rc != 0:
        raise HotfixError("cannot read origin/main")
    return [(p[0], p[1:]) for p in (line.split() for line in out.splitlines()) if p]


def _release_tips(runner):
    rc, out = runner(["git", "for-each-ref", "--format=%(refname:lstrip=2) %(objectname)", "refs/remotes/origin/releases/"])
    return dict(line.split() for line in out.splitlines() if len(line.split()) == 2) if rc == 0 else {}


def make_plan(prs, release_sha, history, tips, runner=default_runner):
    """Check every PR (REST pulls objects, in pick order) and choose the target. One bad PR fails the whole plan."""
    numbers = parse_prs(" ".join(str(pr.get("number")) for pr in prs))
    landed = [landed_commit(pr, history) for pr in prs]
    branch, tip = pick_target(release_sha, tips)
    entries = [{"pr": n, "sha": sha, "flags": " ".join(pick_flags(parents)), "already": already_in(sha, tip, runner)}
               for n, (sha, parents) in zip(numbers, landed)]
    return {"prs": " ".join(map(str, numbers)), "hotfix": hotfix_branch(numbers), "branch": branch, "tip": tip,
            "already": all(e["already"] for e in entries),
            "picks": " ".join(f"{e['pr']}:{e['sha']}" for e in entries if not e["already"]),
            "skipped": " ".join(str(e["pr"]) for e in entries if e["already"]),
            "entries": entries}


def main(argv=None, runner=default_runner, out=sys.stdout):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("prs").add_argument("text")
    sub.add_parser("workflows").add_argument("text")
    p = sub.add_parser("plan")
    p.add_argument("--pr-file", required=True, action="append", help="the REST pulls object of a PR, as JSON; repeat in pick order")
    p.add_argument("--release-sha", type=sha_arg, help="default: origin/release")
    p.add_argument("--limit", type=int, default=HISTORY_LIMIT)
    sub.add_parser("pick").add_argument("picks", nargs="+", type=pick_arg, metavar="PR:SHA")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "prs":
            print(" ".join(map(str, parse_prs(a.text))), file=out)
            return 0
        if a.cmd == "workflows":
            print(json.dumps(parse_workflows(a.text)), file=out)
            return 0
        if a.cmd == "plan":
            prs = []
            for path in a.pr_file:
                with open(path, encoding="utf-8") as f:
                    prs.append(json.load(f))
            release = a.release_sha or runner(["git", "rev-parse", "--verify", "-q", f"{RELEASE_REF}^{{commit}}"])[1].strip()
            print(json.dumps(make_plan(prs, release, _history(runner, a.limit), _release_tips(runner), runner)), file=out)
            return 0
        result = run_picks(a.picks, runner)
    except HotfixError as e:
        print(f"hotfix: {e}", file=sys.stderr)
        return 1
    print(json.dumps(result), file=out)
    return 0 if result["result"] in ("picked", "empty") else 1


if __name__ == "__main__":
    sys.exit(main())
