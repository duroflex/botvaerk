#!/usr/bin/env python3
"""Rules of the reusable "Release cut" workflow (`.github/workflows/reusable-release-cut.yml`). Stdlib only.

  cut.py --repo owner/name --cut-sha S --date D --required-checks "a, b" [--wait-minutes N] [--dry-run] [--output FILE]

A cut releases one commit of main: it creates `releases/<date>` (`-2`, `-3`, ... on the same day) at that commit and fast-forwards
`release` to it, in ONE atomic push without force, so both move or neither does. The first cut creates `release`.
Nothing happens unless every required check run on the commit is green. It stops when `release` is not an ancestor of the commit
(it holds commits that main does not, such as a hotfix): that is the owner's call. No branch is ever deleted or overwritten.
It runs in a clone with full history and origin/* refs. Exit 0 = cut, would cut (--dry-run) or nothing new; 1 = stopped.
--output appends `action=cut|none` for the workflow (only when not stopped).
It runs by file path (`python3 -I .../cut.py`), so it puts the toolkit directory on sys.path itself (for botvaerk_forge).
"""
import argparse
import datetime
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # -I leaves it out

from botvaerk_forge import ForgeError, GitHubForge  # noqa: E402

SHA_RE = re.compile(r"\A[0-9a-f]{40}\Z")
REPO_RE = re.compile(r"\A[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
PREFIX = "releases/"  # not `release/`: git cannot hold the branch `release` and `release/<date>` together
INTERVAL = 30


class CutError(Exception):
    """A rule failed: nothing is pushed."""


def run(argv):
    p = subprocess.run(argv, capture_output=True, text=True, check=False)
    return p.returncode, p.stdout, p.stderr


def parse_checks(text):
    """Check names from a comma or newline separated list. None given is refused: nothing is released unchecked."""
    names = [n.strip() for n in re.split(r"[,\n]", text) if n.strip()]
    if not names:
        raise CutError("no required check given: a release is never cut unchecked")
    return list(dict.fromkeys(names))


def branch_name(date, existing):
    """releases/YYYY-MM-DD, then -2, -3, ... when taken. `existing`: branch names, with or without `origin/`."""
    taken = {b.removeprefix("origin/") for b in existing}
    name, n = f"{PREFIX}{date.isoformat()}", 1
    while name in taken:
        n += 1
        name = f"{PREFIX}{date.isoformat()}-{n}"
    return name


def check_state(check_runs, required):
    """(failed, waiting) names. Per required name the newest run by GitHub Actions counts (a re-run replaces an older one).
    A missing or unfinished one is waiting; any conclusion but success is failed."""
    failed, waiting = [], []
    for name in required:
        mine = [r for r in check_runs if r.get("name") == name and (r.get("app") or {}).get("slug") == "github-actions"]
        newest = max(mine, key=lambda r: (r.get("started_at") or "", r.get("id") or 0), default=None)
        if newest is None or newest.get("status") != "completed":
            waiting.append(name)
        elif newest.get("conclusion") != "success":
            failed.append(name)
    return failed, waiting


def require_green(forge, sha, required, wait_minutes, sleep=time.sleep, clock=time.monotonic):
    end = clock() + wait_minutes * 60
    while True:
        try:
            runs = forge.commit_check_runs(sha)
        except ForgeError as e:
            raise CutError(f"cannot read the check runs of {sha}: {e}") from None
        failed, waiting = check_state(runs, required)
        if failed:
            raise CutError(f"required checks are not green on {sha}: {', '.join(failed)}")
        if not waiting:
            return
        if clock() + INTERVAL > end:
            raise CutError(f"required checks did not finish (or never ran) on {sha}: {', '.join(waiting)}")
        sleep(INTERVAL)


def _commit(ref, runner):
    rc, out, _ = runner(["git", "rev-parse", "--verify", "-q", f"{ref}^{{commit}}"])
    return out.strip() if rc == 0 else None


def _ancestor(a, b, runner):
    rc, _, err = runner(["git", "merge-base", "--is-ancestor", a, b])
    if rc not in (0, 1):
        raise CutError(f"cannot compare {a} with {b}: {err.strip()}")
    return rc == 0


def plan(sha, date, runner=run):
    """{action: cut|none, sha, release (the old pointer or None), branch}. Raises when a fast-forward is not possible."""
    if not SHA_RE.match(sha):
        raise CutError(f"not a full commit sha: {sha!r}")
    if _commit(sha, runner) is None or _commit("origin/main", runner) is None or not _ancestor(sha, "origin/main", runner):
        raise CutError(f"{sha} is not a commit on main")
    release = _commit("refs/remotes/origin/release", runner)
    if release and _ancestor(sha, release, runner):
        return {"action": "none", "sha": sha, "release": release, "branch": None}
    if release and not _ancestor(release, sha, runner):
        raise CutError(f"the branch release ({release}) is not an ancestor of {sha}: it holds commits that main does not have, so it "
                       "cannot fast-forward. Nothing was forced; the owner decides what happens to them.")
    rc, out, err = runner(["git", "for-each-ref", "--format=%(refname:lstrip=3)", f"refs/remotes/origin/{PREFIX}"])
    if rc != 0:
        raise CutError(f"cannot list the release branches: {err.strip()}")
    taken = [PREFIX + b.removeprefix(PREFIX) for b in out.split()]
    return {"action": "cut", "sha": sha, "release": release, "branch": branch_name(date, taken)}


def push(result, runner=run):
    """Both refs in one atomic push, never forced: the server refuses a `release` that is no longer behind the commit."""
    sha, branch = result["sha"], result["branch"]
    rc, _, err = runner(["git", "push", "--atomic", "origin", f"{sha}:refs/heads/{branch}", f"{sha}:refs/heads/release"])
    if rc != 0:
        raise CutError(f"the push was refused, nothing moved: {err.strip()}")


def main(argv=None, runner=run, out=sys.stdout, sleep=time.sleep, clock=time.monotonic, forge=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo", required=True)
    ap.add_argument("--cut-sha", required=True)
    ap.add_argument("--date", required=True, type=datetime.date.fromisoformat, help="UTC calendar day")
    ap.add_argument("--required-checks", required=True, help="comma or newline separated check run (job) names")
    ap.add_argument("--wait-minutes", type=int, default=20)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--output")
    a = ap.parse_args(argv)
    try:
        if not REPO_RE.match(a.repo):
            raise CutError(f"not owner/name: {a.repo!r}")
        required = parse_checks(a.required_checks)
        result = plan(a.cut_sha, a.date, runner)
        if result["action"] == "cut":
            require_green(forge or GitHubForge(a.repo), a.cut_sha, required, a.wait_minutes, sleep, clock)
            if not a.dry_run:
                push(result, runner)
    except CutError as e:
        print(f"Release cut stopped: {e}", file=out)
        return 1
    if result["action"] == "none":
        print(f"Nothing new since the last release: `release` already holds `{a.cut_sha}`.", file=out)
    else:
        verb = "Dry run, nothing pushed. Would create" if a.dry_run else "Created"
        old = f"from `{result['release']}`" if result["release"] else "(first cut, new branch)"
        print(f"{verb} `{result['branch']}` at `{a.cut_sha}` and move `release` there {old}. Green: {', '.join(required)}.", file=out)
    if a.output:
        with open(a.output, "a", encoding="utf-8") as f:
            f.write(f"action={result['action']}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
