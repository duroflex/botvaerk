#!/usr/bin/env python3
"""Branch cleanup: delete remote branches that are explicitly listed or stale, after re-checking each one live.

Environment: GITHUB_REPOSITORY, GITHUB_TOKEN, BRANCHES (names separated by newlines or spaces), STALE (true: also delete
stale branches), DRY_RUN (anything but "false" deletes nothing and prints "would delete"), GITHUB_STEP_SUMMARY (optional).

NEVER, whatever the input: main, release, test, next, the default branch, the head or base of an open PR, a tip commit
newer than 24 h, a name that is not a plain branch name. rc/* and dependabot/* only when listed in BRANCHES.
Stale = the latest same-repo PR with that head is closed and unmerged. Only the git ref of a branch is ever deleted.
Exit 1 on an API error; a skipped branch is not an error.
"""
import os
import re
import sys
import urllib.error
import urllib.parse
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from botvaerk_gh import Api  # noqa: E402

NEVER_EXACT = ("main", "release", "test", "next")
NEVER_UNLESS_LISTED = ("rc/", "dependabot/")
FRESH = timedelta(hours=24)
SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*")
NO_RULE = "not listed and not stale"
TOO_NEW = "tip commit is newer than 24 h"


def valid_name(name):
    return bool(SAFE_NAME.fullmatch(name)) and ".." not in name and not name.endswith(("/", ".lock"))


class Cleanup:
    def __init__(self, api, stale, now=None):
        self.api, self.stale = api, stale
        self.now = now or datetime.now(timezone.utc)
        self.owner = api.repo.split("/")[0]
        self.default = api.get(f"{api.base}/repos/{api.repo}")["default_branch"]

    def check(self, name, listed):
        """(reason, None) when the branch may be deleted, else (None, why not). Live: every call reads GitHub now."""
        if not valid_name(name):
            return None, "not a plain branch name"
        if name in NEVER_EXACT or name == self.default:
            return None, "protected branch name"
        if name.startswith(NEVER_UNLESS_LISTED) and not listed:
            return None, "rc/* and dependabot/* are only deleted when listed"
        q = urllib.parse.quote(name, safe="/")
        head = urllib.parse.quote(f"{self.owner}:{name}", safe="/")
        if self.api.get(f"pulls?state=open&head={head}") or self.api.get(f"pulls?state=open&base={q}"):
            return None, "head or base of an open PR"
        prs = self.api.paginate(f"pulls?state=all&head={head}")
        latest = max(prs, key=lambda p: p["number"], default=None)
        if listed:
            reason = "listed"
        elif self.stale and latest and latest["state"] == "closed" and not latest.get("merged_at"):
            reason = f"PR #{latest['number']} was closed unmerged"
        else:
            return None, NO_RULE
        try:
            tip = self.api.get(f"branches/{q}")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None, "branch is already gone"
            raise
        date = tip["commit"]["commit"]["committer"]["date"]
        if self.now - datetime.fromisoformat(date.replace("Z", "+00:00")) < FRESH:
            return None, TOO_NEW
        return reason, None

    def delete(self, name):
        self.api.delete(f"git/refs/heads/{urllib.parse.quote(name, safe='/')}")


def run(api, listed, stale, dry_run, out=sys.stdout):
    """Print one line per branch and a summary; return (done names, skipped count, error count)."""
    cleanup = Cleanup(api, stale)
    names = list(dict.fromkeys(listed + ([b["name"] for b in api.paginate("branches")] if stale else [])))
    done, skipped, errors = [], 0, 0
    for name in sorted(names):
        try:
            reason, why = cleanup.check(name, name in listed)
            if reason and not dry_run:
                cleanup.delete(name)
        except urllib.error.HTTPError as e:
            errors += 1
            print(f"error {name}: {e}", file=out)
            continue
        if reason:
            done.append(name)
            print(f"{'would delete' if dry_run else 'deleted'} {name}  # {reason}", file=out)
        elif name in listed or why == TOO_NEW:  # a stale-mode branch that is not a candidate stays quiet
            skipped += 1
            print(f"skipped {name}: {why}", file=out)
    print(f"# summary: {len(done)} {'would be deleted' if dry_run else 'deleted'}, {skipped} skipped, {errors} error(s) in {api.repo}", file=out)
    return done, skipped, errors


def main(env=os.environ, out=sys.stdout):
    repo, token = env.get("GITHUB_REPOSITORY"), env.get("GITHUB_TOKEN")
    if not repo or not token:
        print("::error::GITHUB_REPOSITORY and GITHUB_TOKEN are required")
        return 2
    dry_run = env.get("DRY_RUN", "true") != "false"
    try:
        done, _, errors = run(Api(repo, token), list(dict.fromkeys(env.get("BRANCHES", "").split())),
                              env.get("STALE") == "true", dry_run, out)
    except urllib.error.HTTPError as e:
        print(f"::error::{e}")
        return 1
    if env.get("GITHUB_STEP_SUMMARY"):
        with open(env["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(f"## Branch cleanup ({'dry run' if dry_run else 'deleted'})\n\n" + ("".join(f"- `{n}`\n" for n in done) or "Nothing.\n"))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
