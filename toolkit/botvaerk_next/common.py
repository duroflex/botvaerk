"""Shared config and check-reading code of the merge bot (queue and watch). Standard library only; reuses the rules of botvaerk_merge_bot."""
import os
import re
import sys
import time
from datetime import datetime, timezone

import botvaerk_merge_bot as bot
from botvaerk_forge import ci

from . import plan

WORKFLOW_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.ya?ml")   # fullmatch: a bare file name, never a path
BRANCH_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9._-]+)*")


DEFAULT_BOT_LOGIN = "github-actions[bot]"

# what `tested_proof` says about a head: proven green by its group test; tested but not proven (the checks are run);
# unknown (not a queue landing, no test run, or the API failed)
PROVEN, UNPROVEN, UNKNOWN = "proven", "unproven", "unknown"
TESTED_NAME_RE = re.compile(r"(\d{1,9}(?:-\d{1,9})*)(?:\.t\d{1,12}(?:\.again)?)?")   # a test branch name after the prefix


def pusher(forge, cfg):
    """The client for writes to the base branch (ref updates and the revert commit): the App token's when the caller opted in
    (`push_environment`), else the normal one. Every other call keeps the Actions token."""
    return cfg.get("push_forge") or forge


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
        "workflow_ref": ci.workflow_ref(env).strip(),   # the CALLER's workflow file, also in a reusable workflow
        "sleep": time.sleep, "clock": time.monotonic, "now": lambda: datetime.now(timezone.utc),
    }
    for key, default in (("group_size", 1), ("timeout_minutes", 45), ("poll_seconds", 30),
                         ("freeze_timeout_minutes", 90), ("release_wait_max_minutes", 360)):
        raw = env.get("INPUT_" + key.upper(), "").strip()
        try:
            cfg[key] = int(raw) if raw else default
        except ValueError:
            raise ValueError(f"{key} must be a whole number, got {raw!r}") from None
        if cfg[key] < 1:
            raise ValueError(f"{key} must be at least 1")
    cfg["wait"] = env.get("INPUT_WAIT", "").strip() or "hold"
    if cfg["wait"] not in ("hold", "release"):
        raise ValueError(f"wait must be hold or release, got {cfg['wait']!r}")
    if env.get("INPUT_TRUNK", "").strip().lower() != "true":   # the integration-branch mode was removed: never guess it
        raise ValueError("trunk must be true: only trunk mode exists (base is the branch PRs land on)")
    if not BRANCH_RE.fullmatch(cfg["base"]) or cfg["base"] == "release":
        raise ValueError("base must be a branch name (never release)")
    if ".." in cfg["base"] or cfg["base"].endswith(".lock"):   # not a valid git ref name; never build a ref path from it
        raise ValueError("base must not contain '..' or end in '.lock'")
    cfg["test_prefix"] = f"{cfg['base']}-test/"
    for wf in cfg["check_workflows"]:
        if not WORKFLOW_RE.fullmatch(wf):
            raise ValueError(f"check_workflows: {wf!r} is not a workflow file name like checks.yml")
    cfg["release_workflows"] = bot.split_list(env.get("INPUT_RELEASE_WORKFLOWS"))
    caller = cfg["workflow_ref"].split("@")[0].rsplit("/", 1)[-1]
    for wf in cfg["release_workflows"]:
        if not WORKFLOW_RE.fullmatch(wf):
            raise ValueError(f"release_workflows: {wf!r} is not a workflow file name like release.yml")
        if wf == caller:   # its own run would hold it for ever
            raise ValueError(f"release_workflows: {wf!r} is the merge bot's own workflow")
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


def commit_state(forge, sha, branch, required, check_workflows=()):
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
    runs = [r for r in forge.check_runs(sha)
            if r.get("event") == "workflow_dispatch"]   # never a pull_request run (e.g. of a PR from this branch)
    in_scope = [r for r in runs if bot.in_scope(r, forge.repo, None, branch, True, head_sha=sha)]
    latest = bot.latest_runs(runs, forge.repo, None, branch, True, head_sha=sha)
    replaced = [r for r in latest if bot.superseded(r, in_scope)]
    latest = [r for r in latest if r not in replaced]
    jobs, rerun_now = [], []
    for r in sorted(latest, key=lambda r: (len(str(r["id"])), str(r["id"]))):   # one fixed order, so two failed runs are re-run the same way every time
        run_jobs = forge.run_jobs(r["id"])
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


def unbuilt(st, cfg):
    """True when the bot has no run of any check workflow on the commit of `st` (commit_state of the base head)."""
    return bool(cfg["check_workflows"]) and len(st["unchecked"]) == len(cfg["check_workflows"])


def tested_proof(forge, cfg):
    """(head, verdict, why): is the head of base a commit whose group test passed, so that checking it again proves nothing
    new? Read from the API alone: the head is a queue landing, and the bot's runs on its full sha from ONE test branch of
    exactly these PRs, one per check workflow, have every `tested_checks` job concluded success. Anything else, and any
    error, is not PROVEN."""
    head = None
    try:
        head = forge.branch_sha(cfg["base"])
        return (head,) + _judge(forge, cfg, head)
    except Exception as e:   # fail closed: whatever cannot be read is checked
        return head, UNKNOWN, f"reading the test results failed ({bot.code(e, 200)})"


def _judge(forge, cfg, head):
    required, workflows = cfg["tested_checks"], cfg["check_workflows"]
    if not required or not workflows:
        return UNKNOWN, "tested_checks or check_workflows is not set"
    commit = forge.get_commit(head)
    numbers = plan.group_numbers(commit)
    if not numbers or plan.revert_target(commit)[0] is None:
        return UNKNOWN, "the head is not a queue landing"
    prefix = cfg["test_prefix"]
    runs = [r for r in forge.check_runs(head)
            if r.get("event") == "workflow_dispatch" and str(r.get("head_branch")).startswith(prefix)
            and bot.in_scope(r, forge.repo, None, r["head_branch"], True, head_sha=head) and workflow_file(r) in workflows]
    if not runs:
        return UNKNOWN, "no test run of the bot is on this exact commit"
    branches = {r["head_branch"] for r in runs}
    named = TESTED_NAME_RE.fullmatch(min(branches)[len(prefix):])
    if len(branches) != 1 or not named or [int(n) for n in named[1].split("-")] != numbers:
        return UNPROVEN, "the test runs are not from one test branch of these PRs"
    if sorted(workflow_file(r) for r in runs) != sorted(set(workflows)):
        return UNPROVEN, "there is not exactly one test run per check workflow"
    if any(r.get("status") != "completed" and bot.run_attempt(r) > 1 for r in runs):
        return UNPROVEN, "a test run is being re-run"
    jobs = [j for r in runs for j in forge.run_jobs(r["id"])]
    failures, waits = bot.check_status(jobs, required, True)
    if failures or waits:
        return UNPROVEN, "; ".join(failures + waits)
    return PROVEN, f"every tested check succeeded on this exact commit on {bot.code(min(branches))}"


def log_proof(cfg, head, verdict, why):
    what = "not dispatching the checks again" if verdict == PROVEN else "not skipping the checks"
    print(f"{what} on {cfg['base']} at {head or 'an unread head'}: {why}", file=sys.stderr)


def dispatch(forge, cfg, ref):
    """Start the check workflows on `ref` (a push or merge made with the Actions token starts no run by itself)."""
    for wf in cfg["check_workflows"]:
        forge.dispatch_workflow(wf, ref)
