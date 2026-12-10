#!/usr/bin/env python3
"""After an rc/* landed on main, clean up and re-sync the open batches. Standard library only.

Runs on a push to main. It first proves the push is a merged `rc/*` -> `main` PR (commits/{sha}/pulls); anything
else (direct push, other PR, lookup error) does nothing and says why (fail closed: no deletion without proof).
Then:
  - deletes the `batch/*` branches that went into that rc (PR merged into rc/<date>) and whose tip is still the
    merged head (new commits after the merge keep the branch), and the landed rc branch itself;
  - for each remaining `batch/*`: opens a `main -> batch` PR (a merge commit when merged, never a rebase or force
    push, so squashed work is not duplicated), labelled `merge:ready`, with the --check-workflows dispatched
    on ref `main` (the head of that PR; gh_dispatch) and a PR comment saying so; a merge conflict opens an issue naming the batch's outcome issue instead of the label.
Env: GH_TOKEN, GH_REPO (used by gh).
Usage: python3 -m botvaerk_rc.sync_batches --sha <main sha> [--dry-run] [--check-workflows "a.yml b.yml"]
         [--pr-input-workflows "gate.yml"] [--label merge:ready]
"""
import argparse
import os
import re
import sys
import time

from . import gh_dispatch
from .gh_rest import ApiError, GhApi

LABEL = "merge:ready"   # default; --label overrides
RC_RE = re.compile(r"rc/\d{4}-\d{2}-\d{2}")   # fullmatch, never `$` (it lets a trailing newline through)
BATCH_RE = re.compile(r"batch/([0-9]+)-[A-Za-z0-9][A-Za-z0-9._-]*")   # fullmatch


def find_landed_rc(api, sha):
    """(pr or None, reason). A merged same-repo PR rc/<date> -> main whose merge commit is `sha`."""
    try:
        pulls = api.paged(f"repos/{{repo}}/commits/{sha}/pulls")
    except ApiError as e:
        return None, f"could not look up the PR of {sha[:7]} ({e}); failing closed"
    for p in pulls:
        if (p.get("merged_at") and p.get("merge_commit_sha") == sha
                and (p.get("base") or {}).get("ref") == "main"
                and ((p.get("head") or {}).get("repo") or {}).get("full_name") == api.repo
                and RC_RE.fullmatch((p.get("head") or {}).get("ref", ""))):
            return p, f"PR #{p['number']} from {p['head']['ref']}"
    return None, f"{sha[:7]} is not the merge of an rc/* PR into main; nothing to sync"


def merged_batches(api, rc):
    """[(branch, head sha at merge)] for batch/* PRs merged into rc."""
    out = {}
    for p in api.paged(f"repos/{{repo}}/pulls?state=closed&base={rc}"):
        head = p.get("head") or {}
        if (p.get("merged_at") and BATCH_RE.fullmatch(head.get("ref", ""))
                and (head.get("repo") or {}).get("full_name") == api.repo):
            out[head["ref"]] = head["sha"]
    return sorted(out.items())


def delete_if_unchanged(api, branch, merged_sha, dry_run=False):
    """Delete the branch only if its tip is still the merged head. Returns a result text."""
    try:
        tip = api.get(f"repos/{{repo}}/git/ref/heads/{branch}")["object"]["sha"]
    except ApiError as e:
        return "already gone" if e.status == 404 else f"ERROR reading tip: {e}"
    if tip != merged_sha:
        return f"kept: has commits after the merge ({tip[:7]} != {merged_sha[:7]})"
    if not dry_run:
        api.request("DELETE", f"repos/{{repo}}/git/refs/heads/{branch}")
    return "deleted"


def conflict_issue(api, branch, pr_number, dry_run=False):
    """Open an issue (once) for the outcome issue of a batch that conflicts with main."""
    m = BATCH_RE.fullmatch(branch)
    title = f"Merge conflict: main into {branch}"
    for i in api.paged("repos/{repo}/issues?state=open"):
        if "pull_request" not in i and i.get("title") == title:
            return f"issue #{i['number']} already open"
    if dry_run:
        return "would open a conflict issue"
    outcome = f"#{m.group(1)}" if m else "(unknown: branch name has no issue number)"
    body = (f"`main` moved on (an rc landed) and no longer merges cleanly into `{branch}`.\n\n"
            f"- Outcome issue: {outcome}\n- PR: #{pr_number}\n\n"
            f"Fix: in a worktree on `{branch}` run `git merge origin/main` (a merge commit, never rebase or force), "
            f"resolve, and push through a PR. Do not close the PR above; it stays open until it merges.\n")
    created = api.request("POST", "repos/{repo}/issues", {"title": title, "body": body})
    return f"opened issue #{created['number']}"


def mergeable_state(api, number, sleep, tries=5):
    for _ in range(tries):
        m = api.get(f"repos/{{repo}}/pulls/{number}").get("mergeable")
        if m is not None:
            return m
        sleep(3)
    return None


def sync_one(api, branch, dry_run, sleep, workflows=(), pr_input=(), label=LABEL):
    behind = api.get(f"repos/{{repo}}/compare/{branch}...main").get("ahead_by", 0)
    if behind == 0:
        return "up to date with main"
    owner = api.repo.split("/")[0]
    existing = api.get(f"repos/{{repo}}/pulls?state=open&base={branch}&head={owner}:main")
    if dry_run:
        return "would open or refresh a main -> batch PR"
    if existing:
        number, text = existing[0]["number"], "PR already open"
    else:
        number = api.request("POST", "repos/{repo}/pulls", {
            "title": f"Sync main into {branch}", "head": "main", "base": branch,
            "body": ("Keeps the batch current after an rc landed. Merge with a merge commit; "
                     "never rebase or force-push, so squashed work is not duplicated.\n")})["number"]
        text = "PR opened"
    state = mergeable_state(api, number, sleep)
    if state is False:
        return f"{text} #{number}: CONFLICT; {conflict_issue(api, branch, number)}"
    api.request("POST", f"repos/{{repo}}/issues/{number}/labels", {"labels": [label]})
    results, disp = gh_dispatch.run(api, number, workflows, pr_input)
    out = f"{text} #{number}, {label}, checks: {disp}" + ("" if state else " (mergeable not known yet)")
    return f"ERROR {out}" if gh_dispatch.failed(results) else out


def sync(api, sha, dry_run=False, sleep=time.sleep, workflows=(), pr_input=(), label=LABEL):
    """Returns (exit code, [(what, result)])."""
    pr, why = find_landed_rc(api, sha)
    if not pr:
        return (1 if "failing closed" in why else 0), [("main", why)]
    rc, rc_tip = pr["head"]["ref"], pr["head"]["sha"]
    rows, errors = [("main", why)], False
    try:
        merged = merged_batches(api, rc)
        for branch, merged_sha in merged:
            rows.append((branch, delete_if_unchanged(api, branch, merged_sha, dry_run)))
        rows.append((rc, delete_if_unchanged(api, rc, rc_tip, dry_run)))
        refs = api.paged("repos/{repo}/git/matching-refs/heads/batch/")
    except ApiError as e:
        return 1, rows + [("sync", f"ERROR {e}")]
    gone = {b for (b, _), (name, res) in zip(merged, rows[1:]) if res == "deleted" or res == "already gone"}
    for r in sorted(x["ref"][len("refs/heads/"):] for x in refs):
        if r in gone:
            continue
        try:
            res = sync_one(api, r, dry_run, sleep, workflows, pr_input, label)
        except ApiError as e:
            res, errors = f"ERROR {e}", True
        rows.append((r, res))
    errors = errors or any(res.startswith("ERROR") for _, res in rows)
    return (1 if errors else 0), rows


def main(argv=None, api=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--sha", required=True)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--check-workflows", default="", help="workflow files to dispatch on main for each sync PR")
    p.add_argument("--pr-input-workflows", default="", help="the subset that takes the PR number as input `pr`")
    p.add_argument("--label", default=LABEL)
    a = p.parse_args(argv)
    try:
        workflows = gh_dispatch.parse_workflows(a.check_workflows)
        pr_input = gh_dispatch.parse_workflows(a.pr_input_workflows)
    except ValueError as e:
        print(f"bad workflow list: {e}", file=sys.stderr)
        return 2
    if not a.label.strip():
        print("--label must not be empty", file=sys.stderr)
        return 2
    code, rows = sync(api or GhApi(), a.sha, a.dry_run, workflows=workflows, pr_input=pr_input, label=a.label)
    print("\n".join(f"{w}: {r}" for w, r in rows))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write("## Sync batches\n\n" + "\n".join(f"- `{w}`: {r}" for w, r in rows) + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
