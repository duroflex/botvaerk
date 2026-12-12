#!/usr/bin/env python3
"""Housekeeping: delete parked runs, expire old logs and artifacts, and flag stale work in one tracking issue.

1. Parked runs: workflow runs waiting for approval (conclusion or status action_required) whose head repository is this
   repository and whose head commit is the head of an open PR opened by github-actions[bot], or that are older than 1 day
   and whose linked PRs are all closed, while its head commit is not the head of any open PR. The run record is deleted. No other run is touched (a fork PR is never touched).
2. Expiry: logs and artifacts of completed runs created between RETENTION_DAYS + 30 days and RETENTION_DAYS ago (a moving
   window). GitHub lists runs newest first and returns at most 1000 per query, so in a window with more runs the oldest
   are not reached; those fall back to GitHub's own 90-day expiry. The runs that were listed are handled oldest first,
   unless the run's head commit is the head of an open PR. Artifacts that were deliberately kept
   longer (expires_at more than 31 days after creation) stay. Run records stay.
3. Flag, never delete or close: open issues with a `stage:` label and open draft PRs with no update for STALE_DAYS, listed
   in the single open issue "Housekeeping: stale items" (label `cleanup`), which is rewritten each run and closed when empty.
At most MAX_DELETIONS deletions and MAX_CALLS API calls per run (list calls are not counted in MAX_CALLS; a dry run counts what it would do), one second between
writes. The first rate-limit answer (403/429) stops all deletions and exits 1. An error on one item does not stop the rest.
Environment: GITHUB_REPOSITORY, GITHUB_TOKEN, DRY_RUN (anything but "false" sends no writes), RETENTION_DAYS (30),
STALE_DAYS (7), both at most 3650, GITHUB_STEP_SUMMARY (optional). Exit 2 on bad input, 1 on an API error.
"""
import os
import sys
import time
import urllib.error
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from botvaerk_gh import Api  # noqa: E402
from monthly_cleanup import safe  # noqa: E402
from stage_bot import ensure_label  # noqa: E402

BOT = "github-actions[bot]"
TITLE = "Housekeeping: stale items"
LABEL = "cleanup"
MIN_RETENTION_DAYS = 7
CLOSED_PR_GRACE = timedelta(days=1)
MAX_DELETIONS = 300
MAX_CALLS = 600  # all API calls that delete or look something up, 404/410 included
EXPIRY_WINDOW = timedelta(days=30)  # GitHub itself drops logs after 90 days
MAX_ARTIFACT_LIFETIME = timedelta(days=31)  # an artifact kept longer than this was kept on purpose
MAX_DAYS = 3650
WRITE_DELAY = 1.0
MAX_LISTED = 200  # lines in the tracking issue, so the body stays far below the size limit


def parse(date):
    return datetime.fromisoformat(date.replace("Z", "+00:00"))


def rate_limited(e):
    """True for a 429, or a 403 that carries rate-limit signals (a plain 403 is a permission error, not a limit)."""
    code = getattr(e, "code", None)
    if code == 429:
        return True
    if code != 403:
        return False
    headers = getattr(e, "headers", None) or {}
    if headers.get("Retry-After") or str(headers.get("X-RateLimit-Remaining", "")).strip() == "0":
        return True
    try:
        text = e.read().decode("utf-8", "replace").lower()
    except Exception:  # no body to read
        return False
    return "secondary rate limit" in text or "rate limit exceeded" in text


class Housekeeping:
    def __init__(self, api, retention_days, stale_days, now=None, out=sys.stdout, sleep=time.sleep, delay=WRITE_DELAY):
        self.api, self.out, self.sleep, self.delay = api, out, sleep, delay
        self.now = now or datetime.now(timezone.utc)
        self.retention, self.stale = timedelta(days=retention_days), timedelta(days=stale_days)
        self.verb = "would delete" if api.dry_run else "deleted"
        self.deletions = self.errors = self.calls = self.writes = 0
        self.halted = False  # set by the first rate-limit answer
        self.gone = set()  # ids of runs deleted in step 1
        self.counts = {"runs": 0, "run logs": 0, "artifacts": 0, "flagged": 0}
        self.open_prs = []

    def say(self, line):
        print(line, file=self.out)

    def full(self):
        return self.halted or self.deletions >= MAX_DELETIONS or self.calls >= MAX_CALLS

    def failed(self, what, e):
        """Count an error; the first rate-limit answer also stops every further call."""
        self.errors += 1
        if rate_limited(e):
            self.halted = True
            self.say(f"rate limit hit at {what}: {e}; stopping all deletions")
        else:
            self.say(f"error {what}: {e}")

    def attempt(self, what, action, write=True):
        """Run one API call; True when it worked, False when it failed or was not made (budget, rate limit).
        A 404 or 410 is already done: no error, but the call counts against MAX_CALLS."""
        if self.full():
            return False
        if write and self.writes and not self.api.dry_run:
            self.sleep(self.delay)
        self.calls += 1
        self.writes += write
        try:
            action()
            return True
        except OSError as e:
            if getattr(e, "code", None) not in (404, 410):
                self.failed(what, e)
            return False

    def run_step(self, name, step):
        try:
            step()
            return True
        except OSError as e:  # a failed list call: this job is skipped, the others still run
            self.failed(name, e)
            return False

    def delete_run(self, run, why):
        if self.full():
            return
        if self.attempt(f"run {run['id']}", lambda: self.api.delete(f"actions/runs/{run['id']}")):
            self.deletions += 1
            self.counts["runs"] += 1
            self.gone.add(run["id"])
            self.say(f"{self.verb} run {run['id']} ({why})")

    def parked(self):
        runs = {}
        for status in ("action_required", "waiting"):
            for r in self.api.paginate(f"actions/runs?status={status}", "workflow_runs"):
                if r.get("conclusion") == "action_required" or r.get("status") == "action_required":
                    runs[r["id"]] = r
        bot_prs = {p["head"]["ref"]: p for p in self.open_prs
                   if p["user"]["login"] == BOT and p["head"]["repo"]["full_name"] == self.api.repo}
        for r in sorted(runs.values(), key=lambda r: r["id"]):
            if self.full():
                return
            pr = bot_prs.get(r["head_branch"])
            same_repo = (r.get("head_repository") or {}).get("full_name") == self.api.repo
            if pr is not None and same_repo and r["head_sha"] == pr["head"]["sha"]:
                self.delete_run(r, f"parked on bot PR #{pr['number']}")
            elif self.now - parse(r["created_at"]) > CLOSED_PR_GRACE:
                self.delete_closed_pr_run(r)

    def delete_closed_pr_run(self, run):
        """Delete only when every linked PR is closed, the run's commit is not the head of any open PR and the run
        belongs to this repository. A failed or skipped look-up keeps the run."""
        same_repo = (run.get("head_repository") or {}).get("full_name") == self.api.repo
        refs = run.get("pull_requests") or []
        if not refs or not same_repo or run["head_sha"] in {p["head"]["sha"] for p in self.open_prs}:
            return
        closed = []
        for ref in refs:
            found = []
            if not self.attempt(f"lookup of PR #{ref['number']}", lambda: found.append(self.api.get(f"pulls/{ref['number']}")), write=False):
                return
            if found[0]["state"] != "closed":
                return
            closed.append(found[0]["number"])
        self.delete_run(run, f"parked, PR #{closed[0]} is closed")

    def expire(self):
        newest = self.now - self.retention
        oldest = newest - EXPIRY_WINDOW
        open_shas = {p["head"]["sha"] for p in self.open_prs}
        runs = self.api.paginate(f"actions/runs?status=completed&created={oldest:%Y-%m-%d}..{newest:%Y-%m-%d}", "workflow_runs")
        old = {r["id"]: r for r in runs
               if oldest <= parse(r["created_at"]) < newest and r["id"] not in self.gone and r["head_sha"] not in open_shas}
        artifacts = {}
        for a in self.api.paginate("actions/artifacts", "artifacts"):
            if a["expired"] or a["workflow_run"]["id"] not in old:
                continue
            if a.get("created_at") and a.get("expires_at") and parse(a["expires_at"]) - parse(a["created_at"]) > MAX_ARTIFACT_LIFETIME:
                continue  # kept long on purpose
            artifacts.setdefault(a["workflow_run"]["id"], []).append(a)
        for run in sorted(old.values(), key=lambda r: (r["created_at"], r["id"])):  # oldest first
            if self.full():
                return
            self.expire_logs(run)
            self.expire_artifacts(run, artifacts.get(run["id"], []))

    def expire_logs(self, run):
        if self.full():
            return
        if self.attempt(f"logs of run {run['id']}", lambda: self.api.delete(f"actions/runs/{run['id']}/logs")):
            self.deletions += 1
            self.counts["run logs"] += 1
            self.say(f"{self.verb} logs of run {run['id']} (older than {self.retention.days} days)")

    def expire_artifacts(self, run, artifacts):
        n = 0
        for a in artifacts:
            if self.full():
                break
            if self.attempt(f"artifact {a['id']}", lambda: self.api.delete(f"actions/artifacts/{a['id']}")):
                self.deletions += 1
                n += 1
        if n:
            self.counts["artifacts"] += n
            self.say(f"{self.verb} artifacts {n} of run {run['id']}")

    def findings(self):
        cutoff = self.now - self.stale
        out = []
        for i in self.api.paginate("issues?state=open"):
            stages = [l["name"] for l in i["labels"] if l["name"].startswith("stage:")]
            if "pull_request" not in i and stages and parse(i["updated_at"]) < cutoff:
                out.append(f"- issue #{i['number']} {safe(i['title'])} ({safe(stages[0])}): {self.idle(i)}")
        out += [f"- draft PR #{p['number']} {safe(p['title'])}: {self.idle(p)}"
                for p in self.open_prs if p["draft"] and parse(p["updated_at"]) < cutoff]
        return out

    def idle(self, item):
        return f"no update for {(self.now - parse(item['updated_at'])).days} days"

    def flag(self):
        found, dry = self.findings(), self.api.dry_run
        self.counts["flagged"] = len(found)
        tracking = next((i for i in self.api.paginate(f"issues?state=open&labels={LABEL}")
                         if "pull_request" not in i and i["title"] == TITLE), None)
        self.say("\n".join(["stale items:"] + found) if found else "no stale items")
        if found:
            body = ("Written by `scripts/housekeeping.py`. Nothing here is closed or deleted for you; "
                    "this list is rewritten on every run.\n\n" + "\n".join(found[:MAX_LISTED])
                    + (f"\n... {len(found) - MAX_LISTED} more, see the workflow log" if len(found) > MAX_LISTED else ""))
            if tracking is None:
                ensure_label(self.api, LABEL, "c5def5")
                self.api.post("issues", {"title": TITLE, "labels": [LABEL], "body": body})
                self.say(f"{'would open' if dry else 'opened'} issue '{TITLE}'")
            elif tracking["body"] != body:
                self.api.patch(f"issues/{tracking['number']}", {"body": body})
                self.say(f"{'would update' if dry else 'updated'} issue #{tracking['number']}")
        elif tracking is not None:
            self.api.post(f"issues/{tracking['number']}/comments", {"body": "Nothing is stale any more, closing."})
            self.api.patch(f"issues/{tracking['number']}", {"state": "closed"})
            self.say(f"{'would close' if dry else 'closed'} issue #{tracking['number']}")

    def run(self):
        if self.run_step("open PRs", lambda: setattr(self, "open_prs", self.api.paginate("pulls?state=open"))):  # without them nothing is deleted
            for name, step in (("parked runs", self.parked), ("expiry", self.expire)):
                if not self.halted:  # no list call follows a rate-limit answer
                    self.run_step(name, step)
        if not self.halted:
            self.run_step("flagging", self.flag)
        c = self.counts
        capped = ""
        if self.halted:
            capped = ", stopped by the rate limit"
        elif self.full():
            capped = f", stopped at the cap of {MAX_DELETIONS} deletions or {MAX_CALLS} calls"
        self.summary = (f"{c['runs']} run(s), {c['run logs']} run log(s) and {c['artifacts']} artifact(s) "
                        f"{'would be deleted' if self.api.dry_run else 'deleted'}, {c['flagged']} stale item(s), "
                        f"{self.errors} error(s){capped} in {self.api.repo}")
        self.say(f"# summary: {self.summary}")
        return self.errors


def days(env, name, default, minimum):
    try:
        value = int(env.get(name, "").strip() or default)
    except ValueError:
        value = minimum - 1
    if not minimum <= value <= MAX_DAYS:
        print(f"::error::{name} must be a whole number of days, {minimum} to {MAX_DAYS}")
        return None
    return value


def main(env=os.environ, out=sys.stdout, sleep=time.sleep):
    repo, token = env.get("GITHUB_REPOSITORY"), env.get("GITHUB_TOKEN")
    if not repo or not token:
        print("::error::GITHUB_REPOSITORY and GITHUB_TOKEN are required")
        return 2
    retention, stale = days(env, "RETENTION_DAYS", 30, MIN_RETENTION_DAYS), days(env, "STALE_DAYS", 7, 1)
    if retention is None or stale is None:
        return 2
    dry_run = env.get("DRY_RUN", "true") != "false"
    work = Housekeeping(Api(repo, token, dry_run=dry_run), retention, stale, out=out, sleep=sleep)
    errors = work.run()
    if env.get("GITHUB_STEP_SUMMARY"):
        with open(env["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(f"## Housekeeping ({'dry run' if dry_run else 'live'})\n\n{work.summary}\n")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
