"""Releases go first (toolkit/docs/release-priority.md): free shared runners for a release run, give them back after it.

`cancel`: cancel the queued and running PR check runs, and record them. `resume`: run exactly those again, when the PR is
still open with the same head. Only runs that can be run again for an open PR are ever cancelled. Never cancelled: the
calling run, the merge bot's workflows, runs on the default branch or a test branch of the merge bot, any other event
than pull_request, and the runs of a PR with the repair label.

Standard library only. Run names, branch names and PR text are untrusted data: only compared and printed.

Environment: GITHUB_TOKEN, GITHUB_REPOSITORY, GITHUB_RUN_ID, optional GITHUB_OUTPUT and GITHUB_STEP_SUMMARY, and
INPUT_EVENTS, INPUT_PROTECTED_WORKFLOWS, INPUT_REPAIR_LABEL, INPUT_TEST_BRANCH_PREFIX, INPUT_DRY_RUN (cancel),
INPUT_CANCELLED (resume: the list that `cancel` wrote).
"""
import argparse
import json
import os
import sys
import time

import botvaerk_merge_bot as bot
from botvaerk_forge import ForgeError, open_forge

ACTIVE = ("queued", "in_progress", "waiting", "requested", "pending")
EVENTS = ("pull_request",)   # a pull_request_target run carries the base branch and sha, so it would never match a PR head
DEFAULT_PROTECTED = ("merge-bot.yml", "merge-request.yml", "merge-refresh-prs.yml")
# the merge bot's reusable workflows: a run that calls one is the bot's, whatever its file is called
BOT_REUSABLES = ("reusable-next-bot.yml", "reusable-merge-bot.yml", "reusable-refresh-open-prs.yml")
WAIT_SECONDS, POLL_SECONDS, TRIES = 600, 10, 3


def file_name(path):
    return (path or "").split("@")[0].rsplit("/", 1)[-1]


def load_cfg(env, default_branch):
    """Config from the INPUT_* variables; ValueError names the first bad input."""
    events = tuple(bot.split_list(env.get("INPUT_EVENTS"))) or EVENTS
    bad = [e for e in events if e not in EVENTS]
    if bad:
        raise ValueError(f"events may only hold {', '.join(EVENTS)}, got {', '.join(bad)}")
    if not default_branch:
        raise ValueError("the default branch is unknown")
    run_id = (env.get("GITHUB_RUN_ID") or "").strip()
    if not run_id.isdigit():
        raise ValueError("GITHUB_RUN_ID is not set")
    return {"events": events, "default_branch": default_branch, "run_id": int(run_id),
            "protected": set(bot.split_list(env.get("INPUT_PROTECTED_WORKFLOWS")) or DEFAULT_PROTECTED),
            "repair_label": (env.get("INPUT_REPAIR_LABEL") or "").strip() or "next:unblock",
            "test_prefix": (env.get("INPUT_TEST_BRANCH_PREFIX") or "").strip() or f"{default_branch}-test/"}


def _head(pr):
    head = pr.get("head") or {}
    return head.get("sha"), head.get("ref"), (head.get("repo") or {}).get("full_name")


def select(runs, prs, cfg):
    """The records of the runs to cancel: {"id", "attempt", "sha", "prs"}. `prs` are the open PRs. Anything that cannot
    be told for sure (no workflow file, no branch, no open PR at this head) is left running."""
    out = {}
    for run in runs:
        repo = (run.get("head_repository") or {}).get("full_name")
        sha, branch, name = run.get("head_sha"), run.get("head_branch"), file_name(run.get("path"))
        if (run.get("id") == cfg["run_id"] or run.get("event") not in cfg["events"] or run.get("status") not in ACTIVE
                or not name or name in cfg["protected"]
                or any(file_name(w.get("path")) in BOT_REUSABLES for w in run.get("referenced_workflows") or [])
                or not branch or branch == cfg["default_branch"] or branch.startswith(cfg["test_prefix"])
                or not sha or not repo):
            continue
        listed = {p.get("number") for p in run.get("pull_requests") or []}
        related = [p for p in prs if p["number"] in listed or _head(p)[1:] == (branch, repo) or _head(p)[0] == sha]
        if any(cfg["repair_label"] in {lb.get("name") for lb in p.get("labels") or []} for p in related):
            continue
        numbers = sorted(p["number"] for p in related if _head(p)[0] == sha and _head(p)[2] == repo)
        if numbers:   # without an open PR at this head `resume` could not run it again
            out[run["id"]] = {"id": run["id"], "attempt": bot.run_attempt(run), "sha": sha, "prs": numbers}
    return [out[i] for i in sorted(out)]


def cancel(forge, cfg, dry_run=False, done=None):
    """The records of the runs that were cancelled, also appended to `done` one by one, so the caller keeps them if a
    later step fails. Never raises for one run: a release must not stop for this."""
    runs = [r for status in ACTIVE for r in forge.list_runs(status)]
    records = select(runs, forge.list_prs("open"), cfg)
    if dry_run:
        for r in records:
            print(f"dry run: would cancel run {r['id']}")
        return []
    done = [] if done is None else done
    for record in records:
        try:
            forge.cancel_run(record["id"])
        except Exception as e:   # also a network error or timeout
            print(f"::warning::could not cancel run {record['id']}: {bot.code(e, 200)}")
            status = e.status if isinstance(e, ForgeError) else 0
            if 400 <= status < 500:   # 409 = it ended by itself; after a 5xx or no answer it may have been cancelled
                continue
        done.append(record)
        print(f"cancelled run {record['id']} (PR {', '.join('#' + str(n) for n in record['prs'])})")
    return done


def parse_records(text):
    """The list `cancel` wrote (empty text = nothing was cancelled); ValueError when it is not that."""
    records = json.loads(text) if (text or "").strip() else []
    if not isinstance(records, list) or not all(
            isinstance(r, dict) and type(r.get("id")) is int and type(r.get("attempt")) is int
            and isinstance(r.get("prs"), list) and all(type(n) is int for n in r["prs"]) for r in records):
        raise ValueError("cancelled is not the list that mode cancel writes")
    return records


def why_not(forge, run, record):
    """Why this finished run must not run again, or "" when it must."""
    if run.get("conclusion") != "cancelled":
        return f"it ended as {run.get('conclusion')}"
    if bot.run_attempt(run) != record["attempt"]:
        return "it was already run again"
    heads = [forge.get_pr(n) for n in record["prs"]]
    if not any(p.get("state") == "open" and _head(p)[0] == run.get("head_sha") for p in heads):
        return "its PR is closed or has a new head"
    if any(o.get("workflow_id") == run.get("workflow_id") and o.get("event") == run.get("event")
           and o.get("conclusion") != "cancelled" and bot.run_rank(o) > bot.run_rank(run)
           for o in forge.check_runs(run.get("head_sha"))):
        return "a newer run of its workflow exists"
    return ""


def resume(forge, records, sleep=time.sleep, clock=time.monotonic):
    """Run the recorded runs again, oldest first (so the newest wins a shared concurrency group). Returns the ids that
    should have been run again and were not."""
    failed, deadline = [], clock() + WAIT_SECONDS
    for record in sorted(records, key=lambda r: r["id"]):
        run_id = record["id"]
        for attempt in range(1, TRIES + 1):
            try:
                run = forge.get_run(run_id)
                while run.get("status") != "completed" and clock() < deadline:   # still being cancelled
                    sleep(POLL_SECONDS)
                    run = forge.get_run(run_id)
                if run.get("status") != "completed":
                    print(f"::warning::run {run_id} is still {run.get('status')}: run it again by hand")
                    failed.append(run_id)
                    break
                reason = why_not(forge, run, record)
                if reason:
                    print(f"not running run {run_id} again: {reason}")
                else:
                    forge.rerun_run(run_id)
                    print(f"running run {run_id} again")
                break
            except Exception as e:   # also a network error or timeout: the other runs still get their turn
                if attempt == TRIES:
                    print(f"::warning::could not run run {run_id} again: {bot.code(e, 200)}")
                    failed.append(run_id)
                else:
                    sleep(POLL_SECONDS)
    return failed


def write(env_name, text, env):
    if env.get(env_name):
        with open(env[env_name], "a", encoding="utf-8") as f:
            f.write(text + "\n")


def main(argv=None, env=None, forge=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("mode", choices=("cancel", "resume"))
    a = ap.parse_args(argv)
    env = os.environ if env is None else env
    if forge is None:
        token, repo = env.get("GITHUB_TOKEN"), env.get("GITHUB_REPOSITORY")
        if not token or not repo:
            print("GITHUB_TOKEN and GITHUB_REPOSITORY are required", file=sys.stderr)
            return 2
        try:
            forge = open_forge(repo, token)
        except ForgeError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
    if a.mode == "resume":
        try:
            records = parse_records(env.get("INPUT_CANCELLED"))
        except ValueError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        failed = resume(forge, records)
        write("GITHUB_STEP_SUMMARY", f"Release priority: {len(records)} cancelled run(s) checked, "
                                     f"{len(failed)} could not be run again {failed or ''}".rstrip(), env)
        return 1 if failed else 0
    done = []
    try:
        cfg = load_cfg(env, forge.default_branch())
        cancel(forge, cfg, env.get("INPUT_DRY_RUN", "").strip().lower() == "true", done)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except Exception as e:   # best effort: the release goes on without the runners
        print(f"::warning::release priority could not cancel PR checks: {bot.code(e, 200)}")
    finally:   # the record is what resume runs again: write it however this step ends
        text = json.dumps(done, separators=(",", ":"))
        write("GITHUB_OUTPUT", f"cancelled={text}", env)
        write("GITHUB_STEP_SUMMARY", f"Release priority cancelled {len(done)} run(s): `{text}`", env)
    return 0


if __name__ == "__main__":
    sys.exit(main())
