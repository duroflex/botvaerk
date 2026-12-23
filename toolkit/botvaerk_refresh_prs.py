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
  --protected-paths     DEPRECATED extra path globs that are never a trivial change; added to workflows, actions, CODEOWNERS,
                        .botvaerk, toolkit and the top-level `protected_paths` of .botvaerk/config.json (default and base branch)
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
has no QA PASS gate. A startup_failure does not count once a newer dispatch run of that workflow on the same head is
green. A red run that started before a label or "ready for review" less than 60 seconds old is read again once that event is
60 seconds old, because the event starts new runs (#192). A draft PR is never touched again; its owner merges the base, fixes it and marks it ready.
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

import botvaerk_merge_bot as mb
from botvaerk_checks.checks import build_ready_means_ready as rmr
from botvaerk_checks.lib import protected
from botvaerk_forge import ForgeError, GitHubForge, HttpApi

LABEL = "needs:base-merge"
FOOTER = mb.FOOTER
DEFAULT_MAX = 20
RED = ("failure", "timed_out", "startup_failure")  # a cancelled run is a superseded one, not a red one
BRANCH_ISSUE = re.compile(r"^claude/[a-z]+-(\d+)-")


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


def wait_new_head(forge, n, old_sha, sleep, tries=12):
    """update-branch answers 202 before the merge commit exists: poll until the head moves."""
    for _ in range(tries):
        sleep(5)
        sha = (forge.get_pr(n).get("head") or {}).get("sha")
        if sha and sha != old_sha:
            return sha
    return None


def to_draft(forge, pr, reasons):
    """Ready means ready: convert to draft first (the flip itself wakes the owner), then say why."""
    n = pr["number"]
    forge.convert_to_draft(pr)   # raises when it was not converted: never post "converted" then
    body = ("This PR was converted to draft because it is not ready for review:\n"
            + "\n".join(f"- {r}" for r in reasons)
            + "\n\nOwner: merge the base branch into yours (a merge commit), fix the problem, wait for green, then mark "
            f"it ready again and remove the label `{LABEL}` if present. Nobody else needs to act.{FOOTER}")
    forge.add_comment(n, body)


def mark_conflict(forge, pr, base, reason):
    n = pr["number"]
    tip = forge.branch_sha(base)[:12]
    forge.add_labels(n, [LABEL])
    to_draft(forge, pr, [f"`{mb.code(base)}` moved to {tip or 'a new commit'} and could not be merged into this branch "
                       f"automatically ({reason})"])


def clear_conflict(forge, pr):
    if any(lb.get("name") == LABEL for lb in pr.get("labels") or []):
        try:
            forge.remove_label(pr["number"], LABEL)
        except ForgeError as e:
            if e.status != 404:
                raise


def pr_mergeable(forge, n, cfg):
    """GitHub's mergeable flag; None while it is computed, so ask a few times."""
    mergeable = forge.get_pr(n).get("mergeable")
    for _ in range(6):
        if mergeable is not None:
            break
        cfg.get("sleep", time.sleep)(5)
        mergeable = forge.get_pr(n).get("mergeable")
    return mergeable


def notify_owner(forge, pr, base, behind):
    """No push by the bot: ask the owner to merge the base. One comment per base tip, found by a marker."""
    n = pr["number"]
    tip = forge.branch_sha(base)
    marker = f"<!-- refresh-base:{tip} -->"
    if not any(lb.get("name") == LABEL for lb in pr.get("labels") or []):
        forge.add_labels(n, [LABEL])
    if any(marker in (c.get("body") or "") for c in forge.list_comments(n)):
        return "notified", ["owner already told about this base commit"]
    body = (f"{marker}\n`{mb.code(base)}` moved to {tip[:12]} and this PR is {behind} commit(s) behind it. Owner: merge "
            f"`{mb.code(base)}` into this branch (a merge commit) and push; your push runs the checks against the new base. "
            f"The bot does not push to PR branches (its commits would wait for a person to approve the checks).{FOOTER}")
    forge.add_comment(n, body)
    return "notify-owner", [f"{behind} commit(s) behind {base}; owner told"]


def dispatch(forge, head, workflows, pr_workflows=(), number=None):
    """Dispatch `workflows` on the PR branch, and `pr_workflows` too but with the input pr=<number> (workflows that
    judge one PR and refuse a dispatch without it, such as repo checks and the merge gate)."""
    problems = []
    todo = [(wf, None) for wf in workflows] + [(wf, {"pr": str(number)}) for wf in pr_workflows]
    for wf, inputs in todo:
        try:
            forge.dispatch_workflow(wf, head["ref"], inputs)
        except ForgeError as e:
            problems.append(f"dispatch of {mb.code(wf)} failed: {mb.code(e)}")
    return problems


def all_workflows(cfg):
    return list(cfg["dispatch_workflows"]) + [w for w in cfg.get("dispatch_pr_workflows", []) if w not in cfg["dispatch_workflows"]]


def missing_runs(forge, head, workflows):
    """Workflows with no run at all on the head sha (an earlier refresh was cancelled or its dispatch failed)."""
    have = {(r.get("path") or "").split("/")[-1] for r in forge.check_runs(head["sha"])}
    return [wf for wf in workflows if wf not in have]


def refresh_one(forge, pr, base, cfg):
    n, head = pr["number"], pr["head"]
    ok, why = eligible(pr, forge.repo)
    if not ok:
        return "skip", [why]
    cmp_ = forge.compare(base, head["sha"])
    if not cmp_.get("behind_by"):
        if forge.dry_run:
            return "up-to-date", []
        clear_conflict(forge, pr)
        # heal, whatever update_branch says: the owner (or anyone) already brought the PR up to date, but a required
        # workflow has no run at all on the head (a push by a token starts none). A dispatch is not a push to the PR.
        todo = missing_runs(forge, head, all_workflows(cfg))
        if not todo:
            return "up-to-date", []
        problems = dispatch(forge, head, [w for w in todo if w in cfg["dispatch_workflows"]],
                            [w for w in todo if w not in cfg["dispatch_workflows"]], n)  # heal: updated earlier but the checks never started
        return ("error", problems) if problems else ("redispatched", [f"no run for {', '.join(todo)} on {head['sha'][:12]}"])
    if forge.dry_run:
        return "would-update", [f"behind by {cmp_['behind_by']}"]
    if not cfg.get("update_branch"):
        mergeable = pr_mergeable(forge, n, cfg)
        if mergeable is False:  # Ready means ready: a conflicting PR must not sit in the review queue (#93)
            mark_conflict(forge, pr, base, f"GitHub reports a merge conflict, {cmp_['behind_by']} commit(s) behind")
            return "conflict", ["merge conflict with " + mb.code(base)]
        return notify_owner(forge, pr, base, cmp_["behind_by"])
    try:
        forge.update_pr_branch(n, head["sha"])
    except ForgeError as e:
        if is_race(e):
            return "raced", ["head moved while updating; the next push of the base retries"]
        if is_conflict(e):
            mark_conflict(forge, pr, base, mb.code(e))
            return "conflict", [mb.code(e)]
        raise
    clear_conflict(forge, pr)
    new = wait_new_head(forge, n, head["sha"], cfg.get("sleep", time.sleep))
    if not new:
        return "error", ["update-branch accepted but the PR head did not move"]
    problems = dispatch(forge, head, cfg["dispatch_workflows"], cfg.get("dispatch_pr_workflows", []), n)
    return ("error" if problems else "updated"), problems or [f"merged {base} into the PR, checks dispatched on {new[:12]}"]


def startup_cleared(run, runs, repo, head):
    """True for a startup_failure when a newer workflow_dispatch run of the same workflow on the same head commit, from
    this repo and on the PR branch, is green (#389). A startup failure cannot be re-run (403), and latest_runs() never
    lets a dispatch run replace a pull_request run. Whoever started the dispatch: this only decides draft or ready, the
    merge bot judges the runs by its own rules. The newest such run that passed or failed decides. (A newer
    pull_request run needs nothing here: latest_runs() already judges that one.)"""
    if run.get("conclusion") != "startup_failure" or run.get("workflow_id") is None:
        return False
    newer = [r for r in runs if r.get("event") == "workflow_dispatch" and r.get("workflow_id") == run["workflow_id"]
             and r.get("head_sha") == head["sha"] and r.get("head_branch") == head.get("ref")
             and (r.get("head_repository") or {}).get("full_name") == repo and mb.run_rank(r) > mb.run_rank(run)
             and r.get("status") == "completed" and r.get("conclusion") in ("success",) + RED]
    return bool(newer) and max(newer, key=mb.run_rank)["conclusion"] == "success"


def red_runs(forge, pr, cfg):
    """[(run, sentence)] for the latest runs on the PR head that are red."""
    runs = forge.check_runs(pr["head"]["sha"])
    scoped = mb.latest_runs(runs, forge.repo, pr["number"], pr["head"].get("ref"), True, head_sha=pr["head"]["sha"])
    ignore = set(cfg.get("ignore_workflows") or [])
    return [(r, f"workflow run {mb.code(r.get('name') or r.get('path') or r.get('id'))} is {mb.code(r.get('conclusion'))}")
            for r in scoped if r.get("status") == "completed" and r.get("conclusion") in RED
            and (r.get("name") or "") not in ignore and (r.get("path") or "").split("/")[-1] not in ignore
            and not startup_cleared(r, runs, forge.repo, pr["head"])]


def starts_runs(event):
    """Events of a PR that start new runs of a gate: a label, or marked ready for review."""
    return event.get("event") in ("labeled", "ready_for_review")


def pr_comments(forge, pr):
    out = list(forge.list_comments(pr["number"]))
    m = BRANCH_ISSUE.match(pr["head"].get("ref", ""))
    if m:
        try:
            out += forge.list_comments(int(m.group(1)))
        except ForgeError:
            pass
    return out


def guard_one(forge, pr, cfg):
    ok, why = eligible(pr, forge.repo)
    if not ok:
        return "skip", [why]
    mergeable = pr_mergeable(forge, pr['number'], cfg)
    red = red_runs(forge, pr, cfg)
    if mb.settle(forge, pr["number"], [r for r, _ in red], cfg, starts_runs):   # the new run may not be listed yet (#192)
        red = red_runs(forge, pr, cfg)
    problems = [sentence for _, sentence in red]
    trivial = False
    if cfg["qa_gates"]:
        files = forge.pr_files(pr["number"])  # the check measures the diff, not the author
        names = [n for f in files for n in (f["filename"], f.get("previous_filename")) if n]  # a rename lists both paths
        entries = tuple(p.lstrip("/") for p in cfg.get("protected_paths") or [] if p.lstrip("/"))
        entries += protected.from_branches(forge, (pr.get("base") or {}).get("ref"))
        trivial = rmr.is_trivial(names, sum(f.get("additions", 0) + f.get("deletions", 0) for f in files), entries=entries)
    problems += rmr.problems(False, mergeable, pr_comments(forge, pr) if cfg["qa_gates"] else [], cfg["qa_gates"], trivial)
    if not problems:
        if mergeable is True and not forge.dry_run:
            clear_conflict(forge, pr)  # ready again and conflict-free: the label has done its job
        return "ok", []
    if not forge.dry_run:
        to_draft(forge, pr, problems)
    return "drafted", problems


def guard(forge, event, cfg):
    sha = ((event.get("workflow_run") or event.get("check_suite") or {}).get("head_sha")
           or ((event.get("pull_request") or {}).get("head") or {}).get("sha") or "")
    if not sha:
        return [{"pr": None, "decision": "skip", "reasons": ["event carries no head_sha"]}]
    results = []
    for pr in forge.list_prs():
        if (pr.get("head") or {}).get("sha") != sha:
            continue
        try:
            decision, reasons = guard_one(forge, pr, cfg)
        except Exception as e:
            decision, reasons = "error", [f"{type(e).__name__}: {e}"]
        results.append({"pr": pr["number"], "decision": decision, "reasons": reasons})
    return results or [{"pr": None, "decision": "skip", "reasons": ["no open PR has this head"]}]


def run(forge, branch, cfg):
    prs = forge.list_prs(base=branch)
    prs.sort(key=lambda p: p["number"])
    results = []
    todo = []
    for pr in prs:
        ok, why = eligible(pr, forge.repo)  # skipped PRs never use a cap slot
        if ok:
            todo.append(pr)
        else:
            results.append({"pr": pr.get("number"), "decision": "skip", "reasons": [why]})
    for pr in todo[:cfg["max_prs"]]:
        try:
            decision, reasons = refresh_one(forge, pr, branch, cfg)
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
        forge = GitHubForge(api=HttpApi(token, repo, a.dry_run))
        if a.mode == "guard":
            with open(a.event_path, encoding="utf-8") as f:
                results = guard(forge, json.load(f), cfg)
        else:
            results = run(forge, a.branch, cfg)
    except Exception as e:
        print(json.dumps({"decision": "error", "reasons": [f"{type(e).__name__}: {e}"]}))
        return 1
    for r in results:
        print(json.dumps(r))
    return 1 if any(r["decision"] == "error" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
