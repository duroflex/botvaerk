#!/usr/bin/env python3
"""Branch cleanup: delete remote branches that are explicitly listed, stale or merged, after re-checking each one live.

Environment: GITHUB_REPOSITORY, GITHUB_TOKEN, BRANCHES (names separated by newlines or spaces), STALE (true: also delete
stale branches), MERGED (true: also delete branches whose PR was merged), ONLY (one branch name: consider just that branch,
with the merged or stale rule, never together with BRANCHES), MIN_AGE_HOURS (default 24; below 24 only with ONLY), DRY_RUN (anything but "false" deletes nothing and prints "would delete"), GITHUB_STEP_SUMMARY (optional).

NEVER, whatever the input: main, release, test, next, the default branch, the head or base of an open PR, a tip commit
newer than MIN_AGE_HOURS (24 unless ONLY lowers it), a name that is not a plain branch name. rc/*, batch/* and dependabot/* only when listed in BRANCHES (a merged PR into an rc does not prove the rc landed).
Stale = the latest same-repo PR with that head is closed and unmerged.
Merged = the latest same-repo PR with that head is merged AND the branch tip is still that PR's head commit, so commits
pushed after the merge are never lost. Only the git ref of a branch is ever deleted.
Exit 1 on an API error; a skipped branch is not an error.
"""
import math
import os
import re
import sys
import urllib.error
import urllib.parse
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from botvaerk_gh import Api  # noqa: E402

NEVER_EXACT = ("main", "release", "test", "next")
NEVER_UNLESS_LISTED = ("rc/", "dependabot/", "batch/")
FRESH = timedelta(hours=24)
SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*")
NO_RULE = "not listed and not stale"
TOO_NEW = "tip commit is newer than the minimum age"
MOVED_ON = "branch has commits after the PR was merged"
GONE = "branch is already gone"
REPORTED = (TOO_NEW, MOVED_ON, GONE)  # skips worth a line even for a branch that was only a candidate


def valid_name(name):
    return bool(SAFE_NAME.fullmatch(name)) and ".." not in name and not name.endswith(("/", ".lock"))


class Cleanup:
    def __init__(self, api, stale, merged, now=None, min_age=FRESH):
        self.api, self.stale, self.merged, self.min_age = api, stale, merged, min_age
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
            return None, "rc/*, batch/* and dependabot/* are only deleted when listed"
        q = urllib.parse.quote(name, safe="/")
        head = urllib.parse.quote(f"{self.owner}:{name}", safe="/")
        if self.api.get(f"pulls?state=open&head={head}") or self.api.get(f"pulls?state=open&base={q}"):
            return None, "head or base of an open PR"
        prs = self.api.paginate(f"pulls?state=all&head={head}")
        latest = max(prs, key=lambda p: p["number"], default=None)
        closed = latest is not None and latest["state"] == "closed"
        is_merged = closed and bool(latest.get("merged_at"))
        if listed:
            reason = "listed"
        elif self.stale and closed and not is_merged:
            reason = f"PR #{latest['number']} was closed unmerged"
        elif self.merged and is_merged:
            reason = f"PR #{latest['number']} was merged"
        else:
            return None, NO_RULE
        try:
            tip = self.api.get(f"branches/{q}")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None, GONE
            raise
        if not listed and is_merged and latest["head"]["sha"] != tip["commit"]["sha"]:
            return None, MOVED_ON
        date = tip["commit"]["commit"]["committer"]["date"]
        if self.now - datetime.fromisoformat(date.replace("Z", "+00:00")) < self.min_age:
            return None, TOO_NEW
        return reason, None

    def is_gone(self, name):
        """True only when a fresh GET of the branch answers 404."""
        try:
            self.api.get(f"branches/{urllib.parse.quote(name, safe='/')}")
        except urllib.error.HTTPError as e:
            return e.code == 404
        return False

    def delete(self, name):
        self.api.delete(f"git/refs/heads/{urllib.parse.quote(name, safe='/')}")


def run(api, listed, stale, merged, dry_run, out=sys.stdout, only="", min_age=FRESH, now=None):
    """Print one line per branch and a summary; return (done names, skipped count, error count)."""
    cleanup = Cleanup(api, stale, merged, now=now, min_age=min_age)
    every = stale or merged
    names = [only] if only else list(dict.fromkeys(listed + ([b["name"] for b in api.paginate("branches")] if every else [])))
    done, skipped, errors = [], 0, 0
    for name in sorted(names):
        reason = why = None
        try:
            reason, why = cleanup.check(name, name in listed)
            if reason and not dry_run:
                cleanup.delete(name)
        except urllib.error.HTTPError as e:
            if e.code == 422 and reason and cleanup.is_gone(name):  # the ref vanished between the check and the delete
                reason, why = None, GONE
            else:
                errors += 1
                print(f"error {name}: {e}", file=out)
                continue
        if reason:
            done.append(name)
            print(f"{'would delete' if dry_run else 'deleted'} {name}  # {reason}", file=out)
        elif name in listed or name == only or why in REPORTED:  # a stale/merged-mode branch that is not a candidate stays quiet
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
    listed, only = list(dict.fromkeys(env.get("BRANCHES", "").split())), env.get("ONLY", "").strip()
    try:
        hours = float(env.get("MIN_AGE_HOURS", "").strip() or 24)
    except ValueError:
        hours = math.nan
    if not math.isfinite(hours) or hours < 0:
        print("::error::MIN_AGE_HOURS must be a number of hours, 0 or more", file=out)
        return 2
    if only and listed:
        print("::error::ONLY and BRANCHES cannot be combined", file=out)
        return 2
    if hours < 24 and not only:
        print("::error::MIN_AGE_HOURS below 24 is only allowed together with ONLY", file=out)
        return 2
    try:
        done, _, errors = run(Api(repo, token), listed, env.get("STALE") == "true", env.get("MERGED") == "true", dry_run, out,
                              only, timedelta(hours=hours))
    except urllib.error.HTTPError as e:
        print(f"::error::{e}")
        return 1
    if env.get("GITHUB_STEP_SUMMARY"):
        with open(env["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(f"## Branch cleanup ({'dry run' if dry_run else 'deleted'})\n\n" + ("".join(f"- `{n}`\n" for n in done) or "Nothing.\n"))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
