#!/usr/bin/env python3
"""Botvaerk refresh-open-prs: after a branch moves, bring every open PR on it up to date and re-run its checks.

Standard library only. Branch names and PR text are untrusted data: only compared, URL-quoted or printed.

Why: a PR that merged into a base can turn another open PR red (PR 122 added a check, open #114 had no owner for it).
A token merge or push starts no workflows, so the bot also dispatches the required workflows on each updated PR branch.

Environment: GITHUB_TOKEN, GITHUB_REPOSITORY (owner/name).
Options (or env INPUT_BRANCH, INPUT_DISPATCH_WORKFLOWS, INPUT_MAX_PRS):
  --branch              the branch that moved (default $INPUT_BRANCH, then $GITHUB_REF_NAME)
  --dispatch-workflows  comma or newline separated workflow file names (need `on: workflow_dispatch`) run on every updated PR branch
  --mode                refresh (default; push to the base) or guard (a check finished on a PR head; reads --event-path)
  --ignore-workflows    optional comma list of workflow names or file names whose red run does not draft a PR (red by design)
  --qa-gates            optional comma list of gate destinations that count as QA, e.g. validate→deliver; empty = QA gate not required
  --event-path          default $GITHUB_EVENT_PATH (guard mode)
  --max-prs             cap per run, default 20 (lowest PR numbers first, the rest is reported as skipped)
  --dry-run             print the decisions as JSON, send no writes (GETs only)
Per open PR whose base is the branch (same repo only, drafts and heads named `main` skipped; main-to-batch syncs stay with sync-batches):
  not behind the base        -> up-to-date (a workflow with no run on the head, e.g. after a cancelled refresh, is dispatched: redispatched)
  update-branch (merge commit, expected_head_sha) accepted -> updated, then the workflows are dispatched on the PR branch
  conflict, or a token may not write the base's workflow files -> conflict: label needs:base-merge + one comment; the
                              owning thread merges the base itself (a conflict never goes to a person)
  head moved meanwhile (expected_head_sha) -> raced: skipped, the next push of the base retries
Ready means ready: a PR that conflicts is converted to draft with a reason comment (GraphQL convertPullRequestToDraft,
works with GITHUB_TOKEN), and so is a non-draft PR on which a workflow run is red, that conflicts, or (with qa_gates) that
has no QA PASS gate. A draft PR is never touched again; its owner merges the base, fixes it and marks it ready.
Guard mode (--event-path of a workflow_run or check_suite event, or INPUT_MODE=guard) judges the PRs whose head is the
event's head_sha, so a PR that goes red by itself is caught too.
Output: one JSON object per PR: {"pr", "decision", "reasons": [...]}. Exit 1 only if an API call failed for some PR.
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.parse

import botvaerk_merge_bot as mb
from botvaerk_checks.checks import build_ready_means_ready as rmr

LABEL = "needs:base-merge"
FOOTER = mb.FOOTER
DEFAULT_MAX = 20
RED = ("failure", "timed_out", "startup_failure")  # a cancelled run is a superseded one, not a red one
BRANCH_ISSUE = re.compile(r"^claude/[a-z]+-(\d+)-")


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


def to_draft(api, pr, reasons):
    """Ready means ready: convert to draft first (the flip itself wakes the owner), then say why."""
    n = pr["number"]
    if not pr.get("node_id"):
        raise RuntimeError(f"PR {n} has no node_id; cannot convert to draft")
    resp = api.request("POST", "/graphql", {"query": "mutation($id:ID!){convertPullRequestToDraft(input:{pullRequestId:$id})"
                                                     "{pullRequest{isDraft}}}", "variables": {"id": pr["node_id"]}})
    if resp.get("errors") or not (((resp.get("data") or {}).get("convertPullRequestToDraft") or {}).get("pullRequest") or {}).get("isDraft"):
        # GraphQL answers HTTP 200 with errors: never post "converted" when it was not
        raise RuntimeError(f"convertPullRequestToDraft failed for PR {n}: {mb.code(resp.get('errors') or resp)}")
    body = ("This PR was converted to draft because it is not ready for review:\n"
            + "\n".join(f"- {r}" for r in reasons)
            + "\n\nOwner: merge the base branch into yours (a merge commit), fix the problem, wait for green, then mark "
            f"it ready again and remove the label `{LABEL}` if present. Nobody else needs to act.{FOOTER}")
    api.request("POST", f"/repos/{api.repo}/issues/{n}/comments", {"body": body})


def mark_conflict(api, pr, base, reason):
    n = pr["number"]
    tip = (api.get(f"/repos/{api.repo}/branches/{q(base)}").get("commit") or {}).get("sha", "")[:12]
    api.request("POST", f"/repos/{api.repo}/issues/{n}/labels", {"labels": [LABEL]})
    to_draft(api, pr, [f"`{mb.code(base)}` moved to {tip or 'a new commit'} and could not be merged into this branch "
                       f"automatically ({reason})"])


def clear_conflict(api, pr):
    if any(lb.get("name") == LABEL for lb in pr.get("labels") or []):
        try:
            api.request("DELETE", f"/repos/{api.repo}/issues/{pr['number']}/labels/{q(LABEL)}")
        except mb.ApiError as e:
            if e.status != 404:
                raise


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
        todo = missing_runs(api, head, cfg["dispatch_workflows"])
        if not todo:
            return "up-to-date", []
        problems = dispatch(api, head, todo)  # heal: updated earlier but the checks never started
        return ("error", problems) if problems else ("redispatched", [f"no run for {', '.join(todo)} on {head['sha'][:12]}"])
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
    problems = dispatch(api, head, cfg["dispatch_workflows"])
    return ("error" if problems else "updated"), problems or [f"merged {base} into the PR, checks dispatched on {new[:12]}"]


def red_runs(api, pr, cfg):
    runs = api.paged(f"/repos/{api.repo}/actions/runs?head_sha={q(pr['head']['sha'])}", "workflow_runs")
    scoped = mb.latest_runs(runs, api.repo, pr["number"], pr["head"].get("ref"), True)
    ignore = set(cfg.get("ignore_workflows") or [])
    return [f"workflow run {mb.code(r.get('name') or r.get('path') or r.get('id'))} is {mb.code(r.get('conclusion'))}"
            for r in scoped if r.get("status") == "completed" and r.get("conclusion") in RED
            and (r.get("name") or "") not in ignore and (r.get("path") or "").split("/")[-1] not in ignore]


def pr_comments(api, pr):
    out = list(api.paged(f"/repos/{api.repo}/issues/{pr['number']}/comments"))
    m = BRANCH_ISSUE.match(pr["head"].get("ref", ""))
    if m:
        try:
            out += api.paged(f"/repos/{api.repo}/issues/{m.group(1)}/comments")
        except mb.ApiError:
            pass
    return out


def guard_one(api, pr, cfg):
    ok, why = eligible(pr, api.repo)
    if not ok:
        return "skip", [why]
    full = api.get(f"/repos/{api.repo}/pulls/{pr['number']}")
    mergeable = full.get("mergeable")
    for _ in range(3):
        if mergeable is not None:
            break
        cfg.get("sleep", time.sleep)(2)
        mergeable = api.get(f"/repos/{api.repo}/pulls/{pr['number']}").get("mergeable")
    problems = red_runs(api, pr, cfg)
    problems += rmr.problems(False, mergeable, pr_comments(api, pr) if cfg["qa_gates"] else [], cfg["qa_gates"])
    if not problems:
        return "ok", []
    if not api.dry_run:
        to_draft(api, pr, problems)
    return "drafted", problems


def guard(api, event, cfg):
    sha = ((event.get("workflow_run") or event.get("check_suite") or {}).get("head_sha")) or ""
    if not sha:
        return [{"pr": None, "decision": "skip", "reasons": ["event carries no head_sha"]}]
    results = []
    for pr in api.paged(f"/repos/{api.repo}/pulls?state=open"):
        if (pr.get("head") or {}).get("sha") != sha:
            continue
        try:
            decision, reasons = guard_one(api, pr, cfg)
        except Exception as e:
            decision, reasons = "error", [f"{type(e).__name__}: {e}"]
        results.append({"pr": pr["number"], "decision": decision, "reasons": reasons})
    return results or [{"pr": None, "decision": "skip", "reasons": ["no open PR has this head"]}]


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
    ap.add_argument("--mode", default=env("INPUT_MODE") or "refresh", choices=("refresh", "guard"))
    ap.add_argument("--ignore-workflows", default=env("INPUT_IGNORE_WORKFLOWS", ""))
    ap.add_argument("--qa-gates", default=env("INPUT_QA_GATES", ""))
    ap.add_argument("--event-path", default=env("GITHUB_EVENT_PATH", ""))
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    token, repo = env("GITHUB_TOKEN"), env("GITHUB_REPOSITORY")
    if not token or not repo or not (a.branch or a.mode == "guard"):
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
           "qa_gates": mb.split_list(a.qa_gates), "ignore_workflows": mb.split_list(a.ignore_workflows)}
    try:
        api = mb.Api(token, repo, a.dry_run)
        if a.mode == "guard":
            with open(a.event_path, encoding="utf-8") as f:
                results = guard(api, json.load(f), cfg)
        else:
            results = run(api, a.branch, cfg)
    except Exception as e:
        print(json.dumps({"decision": "error", "reasons": [f"{type(e).__name__}: {e}"]}))
        return 1
    for r in results:
        print(json.dumps(r))
    return 1 if any(r["decision"] == "error" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
