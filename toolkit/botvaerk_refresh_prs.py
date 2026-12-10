#!/usr/bin/env python3
"""Botvaerk refresh-open-prs: after a branch moves, bring every open PR on it up to date and re-run its checks.

Standard library only. Branch names and PR text are untrusted data: only compared, URL-quoted or printed.

Why: a PR that merged into a base can turn another open PR red (PR 122 added a check, open #114 had no owner for it).
A token merge or push starts no workflows, so the bot also dispatches the required workflows on each updated PR branch.

Environment: GITHUB_TOKEN, GITHUB_REPOSITORY (owner/name).
Options (or env INPUT_BRANCH, INPUT_DISPATCH_WORKFLOWS, INPUT_MAX_PRS):
  --branch              the branch that moved (default $INPUT_BRANCH, then $GITHUB_REF_NAME)
  --dispatch-workflows  comma or newline separated workflow file names (need `on: workflow_dispatch`) run on every updated PR branch
  --max-prs             cap per run, default 20 (lowest PR numbers first, the rest is reported as skipped)
  --dry-run             print the decisions as JSON, send no writes (GETs only)
Per open PR whose base is the branch (same repo only, drafts and heads named `main` skipped; main-to-batch syncs stay with sync-batches):
  not behind the base        -> up-to-date, nothing sent
  update-branch (merge commit, expected_head_sha) accepted -> updated, then the workflows are dispatched on the PR branch
  conflict, or a token may not write the base's workflow files -> conflict: label needs:base-merge + one comment; the
                              owning thread merges the base itself (a conflict never goes to a person)
  head moved meanwhile (expected_head_sha) -> raced: skipped, the next push of the base retries
Output: one JSON object per PR: {"pr", "decision", "reasons": [...]}. Exit 1 only if an API call failed for some PR.
"""
import argparse
import json
import os
import sys
import time
import urllib.parse

import botvaerk_merge_bot as mb

LABEL = "needs:base-merge"
FOOTER = mb.FOOTER
DEFAULT_MAX = 20


def q(value):
    return urllib.parse.quote(value, safe="")


def eligible(pr, repo):
    """(ok, reason). Same repo only (a token cannot push to a fork), no drafts, never a head named main."""
    head = pr.get("head") or {}
    if (head.get("repo") or {}).get("full_name") != repo:
        return False, "head is in another repository (fork)"
    if pr.get("draft"):
        return False, "draft"
    if head.get("ref") == "main":
        return False, "head is main (main-to-batch syncs belong to sync-batches)"
    return True, ""


def is_conflict(err):
    """True when update-branch failed because the merge cannot be made by this token (conflict or workflow files)."""
    msg = str(err).lower()
    return err.status in (403, 422) and ("conflict" in msg or "workflow" in msg)


def is_race(err):
    return err.status == 422 and "expected head sha" in str(err).lower()


def wait_new_head(api, n, old_sha, sleep, tries=12):
    """update-branch answers 202 before the merge commit exists: poll until the head moves."""
    for _ in range(tries):
        sleep(5)
        sha = (api.get(f"/repos/{api.repo}/pulls/{n}").get("head") or {}).get("sha")
        if sha and sha != old_sha:
            return sha
    return None


def mark_conflict(api, pr, base, reason):
    n = pr["number"]
    if any(lb.get("name") == LABEL for lb in pr.get("labels") or []):
        return  # already flagged: no second comment per push
    api.request("POST", f"/repos/{api.repo}/issues/{n}/labels", {"labels": [LABEL]})
    tip = (api.get(f"/repos/{api.repo}/branches/{q(base)}").get("commit") or {}).get("sha", "")[:12]
    body = (f"`{mb.code(base)}` moved to {tip or 'a new commit'} and this PR could not be brought up to date "
            f"automatically ({reason}). Owner: merge `{mb.code(base)}` into this branch yourself, fix the conflicts and "
            f"push, then the label `{LABEL}` is removed on the next refresh.{FOOTER}")
    api.request("POST", f"/repos/{api.repo}/issues/{n}/comments", {"body": body})


def clear_conflict(api, pr):
    if any(lb.get("name") == LABEL for lb in pr.get("labels") or []):
        try:
            api.request("DELETE", f"/repos/{api.repo}/issues/{pr['number']}/labels/{q(LABEL)}")
        except mb.ApiError as e:
            if e.status != 404:
                raise


def refresh_one(api, pr, base, cfg):
    n, head = pr["number"], pr["head"]
    ok, why = eligible(pr, api.repo)
    if not ok:
        return "skip", [why]
    cmp_ = api.get(f"/repos/{api.repo}/compare/{q(base)}...{q(head['sha'])}")
    if not cmp_.get("behind_by"):
        if not api.dry_run:
            clear_conflict(api, pr)
        return "up-to-date", []
    if api.dry_run:
        return "would-update", [f"behind by {cmp_['behind_by']}"]
    try:
        api.request("PUT", f"/repos/{api.repo}/pulls/{n}/update-branch", {"expected_head_sha": head["sha"]})
    except mb.ApiError as e:
        if is_race(e):
            return "raced", ["head moved while updating; the next push of the base retries"]
        if is_conflict(e):
            mark_conflict(api, pr, base, mb.code(e))
            return "conflict", [mb.code(e)]
        raise
    clear_conflict(api, pr)
    new = wait_new_head(api, n, head["sha"], cfg.get("sleep", time.sleep))
    if not new:
        return "error", ["update-branch accepted but the PR head did not move"]
    problems = []
    for wf in cfg["dispatch_workflows"]:
        try:
            api.request("POST", f"/repos/{api.repo}/actions/workflows/{q(wf)}/dispatches", {"ref": head["ref"]})
        except mb.ApiError as e:
            problems.append(f"dispatch of {mb.code(wf)} failed: {mb.code(e)}")
    return ("error" if problems else "updated"), problems or [f"merged {base} into the PR, checks dispatched on {new[:12]}"]


def run(api, branch, cfg):
    prs = api.paged(f"/repos/{api.repo}/pulls?state=open&base={q(branch)}")
    prs.sort(key=lambda p: p["number"])
    results = []
    for pr in prs[:cfg["max_prs"]]:
        try:
            decision, reasons = refresh_one(api, pr, branch, cfg)
        except Exception as e:  # isolate every failure to this PR
            decision, reasons = "error", [f"{type(e).__name__}: {e}"]
        results.append({"pr": pr.get("number"), "decision": decision, "reasons": reasons})
    for pr in prs[cfg["max_prs"]:]:
        results.append({"pr": pr.get("number"), "decision": "skip", "reasons": [f"over max_prs {cfg['max_prs']}"]})
    return results


def main(argv=None):
    env = os.environ.get
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--branch", default=env("INPUT_BRANCH") or env("GITHUB_REF_NAME", ""))
    ap.add_argument("--dispatch-workflows", default=env("INPUT_DISPATCH_WORKFLOWS", ""))
    ap.add_argument("--max-prs", default=env("INPUT_MAX_PRS") or str(DEFAULT_MAX))
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    token, repo = env("GITHUB_TOKEN"), env("GITHUB_REPOSITORY")
    if not token or not repo or not a.branch:
        print("GITHUB_TOKEN, GITHUB_REPOSITORY and a branch are required", file=sys.stderr)
        return 2
    try:
        max_prs = int(a.max_prs)
        if max_prs < 1:
            raise ValueError
    except ValueError:
        print("error: max_prs must be a positive integer", file=sys.stderr)
        return 2
    cfg = {"dispatch_workflows": mb.split_list(a.dispatch_workflows), "max_prs": max_prs}
    try:
        results = run(mb.Api(token, repo, a.dry_run), a.branch, cfg)
    except Exception as e:
        print(json.dumps({"decision": "error", "reasons": [f"{type(e).__name__}: {e}"]}))
        return 1
    for r in results:
        print(json.dumps(r))
    return 1 if any(r["decision"] == "error" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
