#!/usr/bin/env python3
"""Cut a release candidate. Standard library only.

Creates `rc/<yyyy-mm-dd>` from main (idempotent) and, for every `batch/<issue>-<topic>` whose outcome
issue has ALL sub-issues closed, opens a `batch/* -> rc/<date>` PR labelled `merge:ready`.
"Done" is read from the REST sub-issues API, never from a label. Zero sub-issues, an unreadable issue or any
API failure means NOT ready (fail closed). Safe to run again: an existing rc branch / PR is reused.

Usage: python3 -m botvaerk_rc.cut_rc [--date YYYY-MM-DD] [--only batch/123-topic ...] [--dry-run]
         [--check-workflows "a.yml b.yml"] [--pr-input-workflows "gate.yml"] [--label merge:ready]
Env: GH_TOKEN, GH_REPO (used by gh). Exit 0 = rc branch exists and every ready batch has its PR.
PRs opened with the Actions GITHUB_TOKEN start no pull_request workflows (GitHub rule), so after opening a PR this
dispatches the workflows named by --check-workflows on the batch branch (gh_dispatch). A failed dispatch makes the
row (and the exit code) ERROR: the merge bot would wait forever for checks that never started.
"""
import argparse
import datetime
import os
import re
import sys

from . import gh_dispatch
from .gh_rest import ApiError, GhApi

BATCH_RE = re.compile(r"batch/([0-9]+)-[A-Za-z0-9][A-Za-z0-9._-]*")   # fullmatch: `$` would let a trailing newline through
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")   # fullmatch + valid_date()
LABEL = "merge:ready"   # default; --label overrides
MAIN = "main"


def valid_date(date):
    """True only for a whole-string yyyy-mm-dd that is a real calendar date."""
    if not isinstance(date, str) or not DATE_RE.fullmatch(date):
        return False
    try:
        datetime.date.fromisoformat(date)
    except ValueError:
        return False
    return True


def parse_issue(branch):
    """batch/<issue>-<topic> -> issue number, else None."""
    m = BATCH_RE.fullmatch(branch) if isinstance(branch, str) else None
    return int(m.group(1)) if m else None


def batch_ready(api, issue):
    """(ready, reason). Ready = at least one sub-issue and every one closed. Fail closed on any error."""
    try:
        subs = api.paged(f"repos/{{repo}}/issues/{issue}/sub_issues")
    except ApiError as e:
        return False, f"could not read sub-issues of #{issue} ({e}); failing closed"
    if not subs:
        return False, f"#{issue} has no sub-issues (zero is not done)"
    if any(not isinstance(s, dict) for s in subs):
        return False, f"#{issue}: unexpected sub-issues answer; failing closed"
    open_ = [s.get("number") for s in subs if s.get("state") != "closed"]
    if open_:
        return False, f"#{issue} has {len(open_)} open sub-issue(s): " + ", ".join(f"#{n}" for n in open_[:10])
    return True, f"#{issue}: all {len(subs)} sub-issue(s) closed"


def ensure_rc_branch(api, rc, dry_run=False):
    """Create rc/<date> from main's head if missing. Returns (sha, created)."""
    try:
        return api.get(f"repos/{{repo}}/git/ref/heads/{rc}")["object"]["sha"], False
    except ApiError as e:
        if e.status != 404:
            raise
    main_sha = api.get(f"repos/{{repo}}/git/ref/heads/{MAIN}")["object"]["sha"]
    if not dry_run:
        api.request("POST", "repos/{repo}/git/refs", {"ref": f"refs/heads/{rc}", "sha": main_sha})
    return main_sha, True


def ahead_by(api, branch):
    return api.get(f"repos/{{repo}}/compare/{MAIN}...{branch}").get("ahead_by", 0)


def pr_body(issue, branch, rc, label=LABEL):
    return (f"Batch `{branch}` into release candidate `{rc}` (cut by `botvaerk_rc.cut_rc`).\n\n"
            f"Outcome issue: #{issue}. Every sub-issue of it is closed (read from the API).\n"
            f"The merge bot squash-merges this when the required checks are green on the head and the "
            f"`{label}` label is set; the rc workflow then runs.\n")


def open_pr(api, branch, rc, issue, dry_run=False, label=LABEL):
    """Open (or find) the batch -> rc PR and label it. Returns (number or None, state text)."""
    owner = api.repo.split("/")[0]
    existing = api.get(f"repos/{{repo}}/pulls?state=open&base={rc}&head={owner}:{branch}")
    if existing:
        number, state = existing[0]["number"], "PR already open"
    elif dry_run:
        return None, "would open PR"
    else:
        pr = api.request("POST", "repos/{repo}/pulls", {
            "title": f"Batch {branch} into {rc}", "head": branch, "base": rc, "body": pr_body(issue, branch, rc, label)})
        number, state = pr["number"], "PR opened"
    if not dry_run:
        api.request("POST", f"repos/{{repo}}/issues/{number}/labels", {"labels": [label]})
    return number, state


def cut(api, date, only=None, dry_run=False, workflows=(), pr_input=(), label=LABEL):
    """Returns (rc_branch, [(branch, outcome, detail)]). Raises ApiError when the rc branch itself fails."""
    rc = f"rc/{date}"
    sha, created = ensure_rc_branch(api, rc, dry_run)
    rows = [(rc, "branch created" if created else "branch exists", sha[:7])]
    refs = api.paged("repos/{repo}/git/matching-refs/heads/batch/")
    branches = sorted(r["ref"][len("refs/heads/"):] for r in refs)
    if only:
        branches = [b for b in branches if b in only]
    for b in branches:
        issue = parse_issue(b)
        if issue is None:
            rows.append((b, "skipped", "name is not batch/<issue>-<topic>"))
            continue
        ready, why = batch_ready(api, issue)
        if not ready:
            rows.append((b, "not ready", why))
            continue
        try:
            if ahead_by(api, b) == 0:
                rows.append((b, "skipped", "nothing to merge (not ahead of main)"))
                continue
            number, state = open_pr(api, b, rc, issue, dry_run, label)
            if number is None:
                rows.append((b, state, why))
                continue
            results, text = gh_dispatch.run(api, number, workflows, pr_input, dry_run)
        except ApiError as e:
            rows.append((b, "ERROR", str(e)))
            continue
        if gh_dispatch.failed(results):
            state = f"ERROR: {state}, checks not all dispatched"
        rows.append((b, state, f"#{number}; {text}"))
    return rc, rows


def markdown(rc, rows):
    md = [f"## Cut {rc}", "", "| Branch | Result | Detail |", "|---|---|---|"]
    md += [f"| `{b}` | {r} | {d} |" for b, r, d in rows]
    md += ["", "PRs opened by the Actions token start no checks by themselves, so the script dispatches the configured "
           "workflows on the batch branch. An ERROR row means a dispatch failed."]
    return "\n".join(md) + "\n"


def main(argv=None, api=None, today=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--date", default="")
    p.add_argument("--only", nargs="*", default=[])
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--check-workflows", default="", help="workflow files to dispatch on each batch branch")
    p.add_argument("--pr-input-workflows", default="", help="the subset that takes the PR number as input `pr`")
    p.add_argument("--label", default=LABEL)
    a = p.parse_args(argv)
    date = a.date or (today or datetime.datetime.now(datetime.timezone.utc).date()).isoformat()
    if not valid_date(date):
        print(f"bad --date '{date}', expected YYYY-MM-DD", file=sys.stderr)
        return 2
    try:
        workflows = gh_dispatch.parse_workflows(a.check_workflows)
        pr_input = gh_dispatch.parse_workflows(a.pr_input_workflows)
    except ValueError as e:
        print(f"bad workflow list: {e}", file=sys.stderr)
        return 2
    if not a.label.strip():
        print("--label must not be empty", file=sys.stderr)
        return 2
    api = api or GhApi()
    try:
        rc, rows = cut(api, date, set(a.only) or None, a.dry_run, workflows, pr_input, a.label)
    except (ApiError, KeyError) as e:
        print(f"FAILED: {e}", file=sys.stderr)
        return 1
    print("\n".join(f"{b}: {r} ({d})" for b, r, d in rows))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(markdown(rc, rows))
    return 1 if any(r.startswith("ERROR") for _, r, _ in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
