#!/usr/bin/env python3
"""Botvaerk refresh-open-prs: after a branch moves, bring every open PR on it up to date and re-run its checks.

Standard library only. Branch names and PR text are untrusted data: only compared, URL-quoted or printed.

Why: a PR that merged into a base can turn another open PR red (PR 122 added a check, open #114 had no owner for it).
A token merge or push starts no workflows, so the bot also dispatches the required workflows on each updated PR branch.

Environment: GITHUB_TOKEN, GITHUB_REPOSITORY (owner/name).
Options (or env INPUT_BRANCH, INPUT_DISPATCH_WORKFLOWS, INPUT_UPDATE_BRANCH, INPUT_MAX_PRS):
  --branch              the branch that moved (default $INPUT_BRANCH, then $GITHUB_REF_NAME)
  --dispatch-workflows  comma or newline separated workflow file names (need `on: workflow_dispatch`) run on every updated PR branch
  --update-branch       true: merge the base into the PR with update-branch and dispatch the workflows (bot commits
                        need a person's approval to run pull_request checks); default false: tell the owner instead
  --max-prs             cap per run, default 20 (lowest PR numbers first, the rest is reported as skipped)
  --dry-run             print the decisions as JSON, send no writes (GETs only)
Default: the bot never pushes to a PR branch. A commit authored by github-actions[bot] starts pull_request runs that wait for a
user with write access to approve them (GitHub, 2026-05-21), so the required checks stay pending until a person clicks. The
owner of the PR (the agent that pushes it, whose pushes run checks normally) is told instead: one comment per base tip plus
the label needs:base-merge. With --update-branch (input update_branch: true) the bot merges the base itself, as below.
Per open PR whose base (the update-branch steps below are the opt-in mode) is the branch (same repo only, drafts and heads named `main` skipped; main-to-batch syncs stay with sync-batches):
  not behind the base        -> up-to-date (a workflow with no run on the head, e.g. after a cancelled refresh, is dispatched: redispatched)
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
    tip = (api.get(f"/repos/{api.repo}/branches/{q(base)}").get("commit") or {}).get("sha", "")[:12]
    body = (f"`{mb.code(base)}` moved to {tip or 'a new commit'} and this PR could not be brought up to date "
            f"automatically ({reason}). Owner: merge `{mb.code(base)}` into this branch yourself, fix the conflicts and "
            f"push, then the label `{LABEL}` is removed on the next refresh.{FOOTER}")
    # comment first: the label suppresses later comments, so a failed comment must not leave a label behind
    api.request("POST", f"/repos/{api.repo}/issues/{n}/comments", {"body": body})
    api.request("POST", f"/repos/{api.repo}/issues/{n}/labels", {"labels": [LABEL]})


def clear_conflict(api, pr):
    if any(lb.get("name") == LABEL for lb in pr.get("labels") or []):
        try:
            api.request("DELETE", f"/repos/{api.repo}/issues/{pr['number']}/labels/{q(LABEL)}")
        except mb.ApiError as e:
            if e.status != 404:
                raise


def notify_owner(api, pr, base, behind):
    """No push by the bot: ask the owner to merge the base. One comment per base tip, found by a marker."""
    n = pr["number"]
    tip = (api.get(f"/repos/{api.repo}/branches/{q(base)}").get("commit") or {}).get("sha", "")
    if not tip:
        raise RuntimeError(f"cannot read the tip of {base}")
    marker = f"<!-- refresh-base:{tip} -->"
    if not any(lb.get("name") == LABEL for lb in pr.get("labels") or []):
        api.request("POST", f"/repos/{api.repo}/issues/{n}/labels", {"labels": [LABEL]})
    if any(marker in (c.get("body") or "") for c in api.paged(f"/repos/{api.repo}/issues/{n}/comments")):
        return "notified", ["owner already told about this base commit"]
    body = (f"{marker}\n`{mb.code(base)}` moved to {tip[:12]} and this PR is {behind} commit(s) behind it. Owner: merge "
            f"`{mb.code(base)}` into this branch (a merge commit) and push; your push runs the checks against the new base. "
            f"The bot does not push to PR branches (its commits would wait for a person to approve the checks).{FOOTER}")
    api.request("POST", f"/repos/{api.repo}/issues/{n}/comments", {"body": body})
    return "notify-owner", [f"{behind} commit(s) behind {base}; owner told"]


def dispatch(api, head, workflows):
    problems = []
    for wf in workflows:
        try:
            api.request("POST", f"/repos/{api.repo}/actions/workflows/{q(wf)}/dispatches", {"ref": head["ref"]})
        except mb.ApiError as e:
            problems.append(f"dispatch of {mb.code(wf)} failed: {mb.code(e)}")
    return problems


def missing_runs(api, head, workflows):
    """Workflows with no run at all on the head sha (an earlier refresh was cancelled or its dispatch failed)."""
    have = {(r.get("path") or "").split("/")[-1] for r in api.paged(f"/repos/{api.repo}/actions/runs?head_sha={q(head['sha'])}", "workflow_runs")}
    return [wf for wf in workflows if wf not in have]


def refresh_one(api, pr, base, cfg):
    n, head = pr["number"], pr["head"]
    ok, why = eligible(pr, api.repo)
    if not ok:
        return "skip", [why]
    cmp_ = api.get(f"/repos/{api.repo}/compare/{q(base)}...{q(head['sha'])}")
    if not cmp_.get("behind_by"):
        if api.dry_run:
            return "up-to-date", []
        clear_conflict(api, pr)
        if not cfg.get("update_branch"):
            return "up-to-date", []
        todo = missing_runs(api, head, cfg["dispatch_workflows"])
        if not todo:
            return "up-to-date", []
        problems = dispatch(api, head, todo)  # heal: updated earlier but the checks never started
        return ("error", problems) if problems else ("redispatched", [f"no run for {', '.join(todo)} on {head['sha'][:12]}"])
    if api.dry_run:
        return "would-update", [f"behind by {cmp_['behind_by']}"]
    if not cfg.get("update_branch"):
        return notify_owner(api, pr, base, cmp_["behind_by"])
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
    problems = dispatch(api, head, cfg["dispatch_workflows"])
    return ("error" if problems else "updated"), problems or [f"merged {base} into the PR, checks dispatched on {new[:12]}"]


def run(api, branch, cfg):
    prs = api.paged(f"/repos/{api.repo}/pulls?state=open&base={q(branch)}")
    prs.sort(key=lambda p: p["number"])
    results = []
    todo = []
    for pr in prs:
        ok, why = eligible(pr, api.repo)  # skipped PRs never use a cap slot
        if ok:
            todo.append(pr)
        else:
            results.append({"pr": pr.get("number"), "decision": "skip", "reasons": [why]})
    for pr in todo[:cfg["max_prs"]]:
        try:
            decision, reasons = refresh_one(api, pr, branch, cfg)
        except Exception as e:  # isolate every failure to this PR
            decision, reasons = "error", [f"{type(e).__name__}: {e}"]
        results.append({"pr": pr.get("number"), "decision": decision, "reasons": reasons})
    for pr in todo[cfg["max_prs"]:]:
        results.append({"pr": pr.get("number"), "decision": "skip", "reasons": [f"over max_prs {cfg['max_prs']}"]})
    return results


def main(argv=None):
    env = os.environ.get
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--branch", default=env("INPUT_BRANCH") or env("GITHUB_REF_NAME", ""))
    ap.add_argument("--dispatch-workflows", default=env("INPUT_DISPATCH_WORKFLOWS", ""))
    ap.add_argument("--max-prs", default=env("INPUT_MAX_PRS") or str(DEFAULT_MAX))
    ap.add_argument("--update-branch", default=env("INPUT_UPDATE_BRANCH", ""))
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
    cfg = {"dispatch_workflows": mb.split_list(a.dispatch_workflows), "max_prs": max_prs,
           "update_branch": a.update_branch.strip().lower() in ("true", "1", "yes")}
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
