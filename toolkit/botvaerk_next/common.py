"""Shared config and check-reading code of the `next` flow. Standard library only; reuses the rules of botvaerk_merge_bot."""
import os
import re
import time
from datetime import datetime, timezone

import botvaerk_merge_bot as bot

from . import plan

WORKFLOW_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.ya?ml")   # fullmatch: a bare file name, never a path
BRANCH_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9._-]+)*")


DEFAULT_BOT_LOGIN = "github-actions[bot]"


def pusher(api, cfg):
    """The client for writes to the base branch (ref updates and the revert commit): the App token's when the caller opted in
    (`push_environment`), else the normal one. Every other call keeps the Actions token."""
    return cfg.get("push_api") or api


def load_cfg(env=None):
    """Config from INPUT_* variables (the reusable workflow's inputs). ValueError names the first bad input."""
    env = os.environ if env is None else env
    cfg = {
        "base": env.get("INPUT_BASE", "").strip(),
        "pr_checks": bot.split_list(env.get("INPUT_PR_CHECKS")),
        "tested_checks": bot.split_list(env.get("INPUT_TESTED_CHECKS")),
        "check_workflows": bot.split_list(env.get("INPUT_CHECK_WORKFLOWS")),
        "protected_paths": bot.split_list(env.get("INPUT_PROTECTED_PATHS")),
        "land_protected": env.get("INPUT_LAND_PROTECTED", "").strip().lower() in ("true", "1", "yes"),
        "protected_required_checks": bot.split_list(env.get("INPUT_PROTECTED_REQUIRED_CHECKS")),
        "flake_file": env.get("INPUT_FLAKE_FILE", "").strip(),
        "revert_label": env.get("INPUT_REVERT_LABEL", "next:reverted").strip(),
        "unblock_label": env.get("INPUT_UNBLOCK_LABEL", "next:unblock").strip(),
        "bot_login": env.get("INPUT_BOT_LOGIN", "").strip() or DEFAULT_BOT_LOGIN,   # identity of the bot's own pushes (App: `<slug>[bot]`)
        "sleep": time.sleep, "clock": time.monotonic, "now": lambda: datetime.now(timezone.utc),
    }
    for key, default in (("group_size", 1), ("timeout_minutes", 45), ("poll_seconds", 30),
                         ("freeze_timeout_minutes", 90)):
        raw = env.get("INPUT_" + key.upper(), "").strip()
        try:
            cfg[key] = int(raw) if raw else default
        except ValueError:
            raise ValueError(f"{key} must be a whole number, got {raw!r}") from None
        if cfg[key] < 1:
            raise ValueError(f"{key} must be at least 1")
    raw = env.get("INPUT_FREEZE_WHILE_RELEASE_PR_READY", "").strip().lower()
    if raw not in ("", "true", "false"):
        raise ValueError(f"freeze_while_release_pr_ready must be true or false, got {raw!r}")
    cfg["freeze_while_release_pr_ready"] = raw != "false"   # default on
    raw = env.get("INPUT_TRUNK", "").strip().lower()
    if raw not in ("", "true", "false"):
        raise ValueError(f"trunk must be true or false, got {raw!r}")
    cfg["trunk"] = raw == "true"   # default off: base is an integration branch, never main
    blocked = ("release",) if cfg["trunk"] else bot.HARD_BLOCKED
    if not BRANCH_RE.fullmatch(cfg["base"]) or cfg["base"] in blocked:
        raise ValueError("base must be an integration branch name (never release, and main only with trunk: true)")
    if ".." in cfg["base"] or cfg["base"].endswith(".lock"):   # not a valid git ref name; never build a ref path from it
        raise ValueError("base must not contain '..' or end in '.lock'")
    cfg["test_prefix"] = f"{cfg['base']}-test/" if cfg["trunk"] else "next-test/"   # non-trunk: unchanged, whatever the base
    for wf in cfg["check_workflows"]:
        if not WORKFLOW_RE.fullmatch(wf):
            raise ValueError(f"check_workflows: {wf!r} is not a workflow file name like checks.yml")
    return cfg


def age_minutes(cfg, stamp):
    """Minutes since an ISO timestamp of the API, or None if it cannot be read."""
    try:
        t = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    return ((cfg["now"]() - (t if t.tzinfo else t.replace(tzinfo=timezone.utc))).total_seconds()) / 60


def started(run):
    return run.get("run_started_at") or run.get("created_at") or ""


def workflow_file(run):
    """Bare file name of the workflow of a run (`.github/workflows/checks.yml` -> `checks.yml`)."""
    return (run.get("path") or "").split("@")[0].rsplit("/", 1)[-1]


def rerunnable(run, run_jobs, required):
    """A run that is done, did not succeed overall, has a failed required job and was never re-run: its failed jobs can be re-run
    at once, while other runs on the head still go on (a run still queued or running, one that succeeded, or one already re-run, is never picked)."""
    return (run.get("status") == "completed" and run.get("conclusion") not in (None, "success")
            and (run.get("run_attempt") or 1) < 2 and any(
        j.get("name") in required and j.get("status") == "completed" and j.get("conclusion") != "success" for j in run_jobs))


def commit_state(api, sha, branch, required, check_workflows=()):
    """State of the required job names on one commit, read from the workflow_dispatch runs the bot itself dispatched on `branch`
    (a dispatch by a person or a local script is ignored, see botvaerk_merge_bot.in_scope).

    Returns {"state": green|wait|red, "failed": [job names], "seen": any run of the bot on this commit, "attempt": highest run attempt, "failed_runs": [run ids],
    "rerun_now": [run ids of finished, never re-run runs with a failed required job, whatever else is still running],
    "since": oldest start of those runs, "pending_since": oldest start of those still queued or running, "reasons": [...],
    "unchecked": [check workflow files], see below}. A failure only counts as red (a revert) once nothing is
    still running; a first failure is re-run at once (`rerun_now`), so a re-run in flight is never reverted.

    No bot verdict: when `check_workflows` is given and a required job is missing because the bot has dispatched none of
    the workflows that carry it on this commit (a person merged or dispatched them: not the bot's run), that is not red but
    "wait", and `unchecked` names those workflows (the watch dispatches them). A bot run of such a workflow that finished
    without the job stays a real red. A red with no failed run (a skipped or renamed
    required job, a typo in tested_checks, a caller without check_workflows) has nothing to re-run and proves no PR broke
    anything: `missing` is True, the watch only reports it (never re-runs, never reverts) and `reasons` says why.
    "checks_since" is the oldest start of a bot run of a check workflow (None while there is none)."""
    runs = [r for r in api.paged(f"/repos/{api.repo}/actions/runs?head_sha={sha}", "workflow_runs")
            if r.get("event") == "workflow_dispatch"]   # never a pull_request run (e.g. of a next -> main PR)
    in_scope = [r for r in runs if bot.in_scope(r, api.repo, None, branch, True)]
    latest = bot.latest_runs(runs, api.repo, None, branch, True)
    replaced = [r for r in latest if bot.superseded(r, in_scope)]
    latest = [r for r in latest if r not in replaced]
    jobs, rerun_now = [], []
    for r in sorted(latest, key=lambda r: (len(str(r["id"])), str(r["id"]))):   # one fixed order, so two failed runs are re-run the same way every time
        run_jobs = api.paged(f"/repos/{api.repo}/actions/runs/{r['id']}/jobs", "jobs")
        jobs += run_jobs
        if rerunnable(r, run_jobs, required):
            rerun_now.append(r["id"])
    done = bool(latest) and not replaced and all(r.get("status") == "completed" for r in latest)
    failures, waits = bot.check_status(jobs, required, done)
    failed = sorted({j["name"] for j in jobs if j.get("name") in required and j.get("status") == "completed"
                     and j.get("conclusion") != "success"})
    state = plan.WAIT if waits or replaced else plan.RED if failures else plan.GREEN
    failed_runs = [r["id"] for r in latest if r.get("conclusion") not in (None, "success")]
    reasons = failures or waits
    reported = {j.get("name") for j in jobs}
    ran = {workflow_file(r) for r in in_scope}
    unchecked = [w for w in check_workflows if w not in ran]
    if unchecked and not failed and any(n not in reported for n in required):
        state, reasons = plan.WAIT, [f"no bot run of {bot.code(', '.join(unchecked))} on this commit yet (a person's merge or "
                                     "dispatch gives the bot no verdict): the watch starts the checks"]
    else:
        unchecked = []
    attempt = max((r.get("run_attempt") or 1 for r in latest), default=1)
    missing = state == plan.RED and not failed_runs
    if missing:
        names = ", ".join(bot.code(n) for n in sorted(n for n in required if n not in reported)) or "a required job"
        reasons = [f"required job(s) {names} missing from finished bot runs: check tested_checks/job names "
                   "(and that the check workflows are in check_workflows); no run failed, so the watch does not revert or re-run"]
    return {"state": state, "failed": failed, "reasons": reasons, "unchecked": unchecked, "missing": missing,
            "checks_since": min((started(r) for r in in_scope if workflow_file(r) in check_workflows), default=None),
            "seen": bool(in_scope), "attempt": attempt,
            "since": min((started(r) for r in latest), default=None),
            "pending_since": min((started(r) for r in latest if r.get("status") != "completed"), default=None),
            "failed_runs": failed_runs, "rerun_now": rerun_now}


def dispatch(api, cfg, ref):
    """Start the check workflows on `ref` (a push or merge made with the Actions token starts no run by itself)."""
    for wf in cfg["check_workflows"]:
        api.request("POST", f"/repos/{api.repo}/actions/workflows/{wf}/dispatches", {"ref": ref})


def head_sha(api, branch):
    return api.get(f"/repos/{api.repo}/git/ref/heads/{branch}")["object"]["sha"]
