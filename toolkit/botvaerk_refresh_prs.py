#!/usr/bin/env python3
"""Botvaerk refresh-open-prs: after a branch moves, bring every open PR on it up to date and re-run its checks.

Standard library only. Branch names and PR text are untrusted data: only compared, URL-quoted or printed.

Why: a PR that merged into a base can turn another open PR red (PR 122 added a check, open #114 had no owner for it).
A token merge or push starts no workflows, so the bot also dispatches the required workflows on each updated PR branch.

Environment: GITHUB_TOKEN, GITHUB_REPOSITORY (owner/name).
Options (or env INPUT_BRANCH, INPUT_DISPATCH_WORKFLOWS, INPUT_UPDATE_BRANCH, INPUT_MAX_PRS):
  --branch              the branch that moved (default $INPUT_BRANCH, then $GITHUB_REF_NAME)
  --dispatch-workflows  comma or newline separated workflow file names (need `on: workflow_dispatch`) run on every updated PR branch
  --dispatch-pr-workflows  like --dispatch-workflows, but dispatched with the input pr=<PR number> (workflows that take `pr`:
                        repo checks, changelog fragments, secret scan, the merge gate); env INPUT_DISPATCH_PR_WORKFLOWS
  --mode                refresh (default; push to the base) or guard (a check finished on a PR head; reads --event-path)
  --ignore-workflows    optional comma list of workflow names or file names whose red run does not draft a PR (red by design)
  --protected-paths     optional comma list of path globs that are never a trivial change (default: workflows, actions, CODEOWNERS, .botvaerk, toolkit)
  --qa-gates            optional comma list of gate destinations that count as QA, e.g. validate→deliver; empty = QA gate not required
  --event-path          default $GITHUB_EVENT_PATH (guard mode)
  --update-branch       true: merge the base into the PR with update-branch and dispatch the workflows (bot commits
                        need a person's approval to run pull_request checks); default false: tell the owner instead
  --max-prs             cap per run, default 20 (lowest PR numbers first, the rest is reported as skipped)
  --dry-run             print the decisions as JSON, send no writes (GETs only)
Default: the bot never pushes to a PR branch. A commit authored by github-actions[bot] starts pull_request runs that wait for a
user with write access to approve them (GitHub, 2026-05-21), so the required checks stay pending until a person clicks. The
owner of the PR (the agent that pushes it, whose pushes run checks normally) is told instead: one comment per base tip plus
the label needs:base-merge. With --update-branch (input update_branch: true) the bot merges the base itself, as below.
Per open PR whose base (the update-branch steps below are the opt-in mode) is the branch (same repo only, drafts and heads named `main` skipped; main-to-next syncs stay with the next bot):
  not behind the base        -> up-to-date (a workflow with no run on the head, e.g. after a cancelled refresh, is dispatched: redispatched)
  update-branch (merge commit, expected_head_sha) accepted -> updated, then the workflows are dispatched on the PR branch
  conflict, or a token may not write the base's workflow files -> conflict: label needs:base-merge + one comment; the
                              owning thread merges the base itself (a conflict never goes to a person)
  head moved meanwhile (expected_head_sha) -> raced: skipped, the next push of the base retries
Ready means ready: a PR that conflicts is converted to draft with a reason comment (GraphQL convertPullRequestToDraft,
works with GITHUB_TOKEN), and so is a non-draft PR on which a workflow run is red, that conflicts, or (with qa_gates) that
has no QA PASS gate. A draft PR is never touched again; its owner merges the base, fixes it and marks it ready.
Guard mode (--event-path of a workflow_run, check_suite or pull_request(_target) event, or INPUT_MODE=guard) judges the PRs whose head is the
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
from botvaerk_forge import HttpApi
from botvaerk_gate.gh_rest import ApiError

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
        return False, "head is main (main-to-next syncs belong to the next bot)"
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
        except ApiError as e:
            if e.status != 404:
                raise


def pr_mergeable(api, n, cfg):
    """GitHub's mergeable flag; None while it is computed, so ask a few times."""
    mergeable = api.get(f"/repos/{api.repo}/pulls/{n}").get("mergeable")
    for _ in range(6):
        if mergeable is not None:
            break
        cfg.get("sleep", time.sleep)(5)
        mergeable = api.get(f"/repos/{api.repo}/pulls/{n}").get("mergeable")
    return mergeable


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


def dispatch(api, head, workflows, pr_workflows=(), number=None):
    """Dispatch `workflows` on the PR branch, and `pr_workflows` too but with the input pr=<number> (workflows that
    judge one PR and refuse a dispatch without it, such as repo checks and the merge gate)."""
    problems = []
    todo = [(wf, {"ref": head["ref"]}) for wf in workflows]
    todo += [(wf, {"ref": head["ref"], "inputs": {"pr": str(number)}}) for wf in pr_workflows]
    for wf, body in todo:
        try:
            api.request("POST", f"/repos/{api.repo}/actions/workflows/{q(wf)}/dispatches", body)
        except ApiError as e:
            problems.append(f"dispatch of {mb.code(wf)} failed: {mb.code(e)}")
    return problems


def all_workflows(cfg):
    return list(cfg["dispatch_workflows"]) + [w for w in cfg.get("dispatch_pr_workflows", []) if w not in cfg["dispatch_workflows"]]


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
        # heal, whatever update_branch says: the owner (or anyone) already brought the PR up to date, but a required
        # workflow has no run at all on the head (a push by a token starts none). A dispatch is not a push to the PR.
        todo = missing_runs(api, head, all_workflows(cfg))
        if not todo:
            return "up-to-date", []
        problems = dispatch(api, head, [w for w in todo if w in cfg["dispatch_workflows"]],
                            [w for w in todo if w not in cfg["dispatch_workflows"]], n)  # heal: updated earlier but the checks never started
        return ("error", problems) if problems else ("redispatched", [f"no run for {', '.join(todo)} on {head['sha'][:12]}"])
    if api.dry_run:
        return "would-update", [f"behind by {cmp_['behind_by']}"]
    if not cfg.get("update_branch"):
        mergeable = pr_mergeable(api, n, cfg)
        if mergeable is False:  # Ready means ready: a conflicting PR must not sit in the review queue (#93)
            mark_conflict(api, pr, base, f"GitHub reports a merge conflict, {cmp_['behind_by']} commit(s) behind")
            return "conflict", ["merge conflict with " + mb.code(base)]
        return notify_owner(api, pr, base, cmp_["behind_by"])
    try:
        api.request("PUT", f"/repos/{api.repo}/pulls/{n}/update-branch", {"expected_head_sha": head["sha"]})
    except ApiError as e:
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
    problems = dispatch(api, head, cfg["dispatch_workflows"], cfg.get("dispatch_pr_workflows", []), n)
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
        except ApiError:
            pass
    return out


def guard_one(api, pr, cfg):
    ok, why = eligible(pr, api.repo)
    if not ok:
        return "skip", [why]
    mergeable = pr_mergeable(api, pr['number'], cfg)
    problems = red_runs(api, pr, cfg)
    trivial = False
    if cfg["qa_gates"]:
        files = api.paged(f"/repos/{api.repo}/pulls/{pr['number']}/files")  # the check measures the diff, not the author
        names = [n for f in files for n in (f["filename"], f.get("previous_filename")) if n]  # a rename lists both paths
        trivial = rmr.is_trivial(names, sum(f.get("additions", 0) + f.get("deletions", 0) for f in files),
                                 cfg.get("protected_paths") or rmr.PROTECTED)
    problems += rmr.problems(False, mergeable, pr_comments(api, pr) if cfg["qa_gates"] else [], cfg["qa_gates"], trivial)
    if not problems:
        if mergeable is True and not api.dry_run:
            clear_conflict(api, pr)  # ready again and conflict-free: the label has done its job
        return "ok", []
    if not api.dry_run:
        to_draft(api, pr, problems)
    return "drafted", problems


def guard(api, event, cfg):
    sha = ((event.get("workflow_run") or event.get("check_suite") or {}).get("head_sha")
           or ((event.get("pull_request") or {}).get("head") or {}).get("sha") or "")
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
    ap.add_argument("--dispatch-pr-workflows", default=env("INPUT_DISPATCH_PR_WORKFLOWS", ""))
    ap.add_argument("--max-prs", default=env("INPUT_MAX_PRS") or str(DEFAULT_MAX))
    ap.add_argument("--mode", default=env("INPUT_MODE") or "refresh", choices=("refresh", "guard"))
    ap.add_argument("--ignore-workflows", default=env("INPUT_IGNORE_WORKFLOWS", ""))
    ap.add_argument("--protected-paths", default=env("INPUT_PROTECTED_PATHS", ""))
    ap.add_argument("--qa-gates", default=env("INPUT_QA_GATES", ""))
    ap.add_argument("--event-path", default=env("GITHUB_EVENT_PATH", ""))
    ap.add_argument("--update-branch", default=env("INPUT_UPDATE_BRANCH", ""))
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
    cfg = {"dispatch_workflows": mb.split_list(a.dispatch_workflows),
           "dispatch_pr_workflows": mb.split_list(a.dispatch_pr_workflows), "max_prs": max_prs,
           "update_branch": a.update_branch.strip().lower() in ("true", "1", "yes"),
           "qa_gates": mb.split_list(a.qa_gates), "ignore_workflows": mb.split_list(a.ignore_workflows),
           "protected_paths": mb.split_list(a.protected_paths)}
    try:
        api = HttpApi(token, repo, a.dry_run)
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
