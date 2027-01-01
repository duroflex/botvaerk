#!/usr/bin/env python3
"""Daily learning signals: counts and PR numbers from GitHub for one date window, no free text, no LLM.

Writes signals/<until>.json and prints a short markdown summary.
Usage: learning_signals.py [--repo OWNER/REPO] [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--out signals]
Defaults: GITHUB_REPOSITORY, the day before --until, today (UTC). Needs the `gh` CLI, signed in (the forge without a token).
"""
import argparse
import datetime
import json
import os
import re
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from flow_report import FENCE  # noqa: E402
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "toolkit"))
from botvaerk_forge import open_forge  # noqa: E402

REWORK_COMMITS = 3
RED = ("failure", "timed_out")
MAX_PAGES = 10
# "Verdict: FAIL" (stage gates) or "Overall: FAIL" (QA report template), optionally bold, optionally followed by a note
FAIL_VERDICT = re.compile(r"^[*_ ]*(?:Verdict|Overall):?[*_ ]*FAIL[*_ ]*(?:[(—-].*)?$", re.M)
CLOSES = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)[: ]+#(\d+)", re.I)


def parse_time(s):
    return datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))


def is_rework_commit(c, opened):
    """A commit made after the PR opened that is not a merge from main."""
    is_merge = len(c.get("parents", [])) > 1 or c["commit"].get("message", "").startswith("Merge ")
    return not is_merge and parse_time(c["commit"]["committer"]["date"]) > opened


def has_fail_verdict(comments):
    return any(FAIL_VERDICT.search(FENCE.sub("", c.get("body") or "")) for c in comments)


def collect(repo, since, until, forge=None):
    """since and until are dates; the window is [since 00:00, until 00:00) UTC."""
    forge = forge or open_forge(repo)
    start = datetime.datetime.combine(since, datetime.time(), datetime.timezone.utc)
    end = datetime.datetime.combine(until, datetime.time(), datetime.timezone.utc)
    prs = forge.recent_closed_prs(stop=lambda p: parse_time(p["updated_at"]) < start, max_pages=MAX_PAGES)
    merged = [p for p in prs if p.get("merged_at") and start <= parse_time(p["merged_at"]) < end]
    rework, qa_fail = [], []
    for p in merged:
        n, opened = p["number"], parse_time(p["created_at"])
        if sum(is_rework_commit(c, opened) for c in forge.pr_commits(n)) >= REWORK_COMMITS:
            rework.append(n)
        linked = {int(i) for i in CLOSES.findall(p.get("body") or "")}
        if any(has_fail_verdict(forge.list_comments(i)) for i in [n, *sorted(linked - {n})]):
            qa_fail.append(n)
    main_commits = forge.branch_commits("main", f"{start:%Y-%m-%dT%H:%M:%SZ}", f"{end:%Y-%m-%dT%H:%M:%SZ}")
    red = sum(r.get("conclusion") in RED for c in main_commits for r in forge.commit_check_runs(c["sha"], first_page_only=True))
    hours = [(parse_time(p["merged_at"]) - parse_time(p["created_at"])).total_seconds() / 3600 for p in merged]
    return {
        "since": since.isoformat(), "until": until.isoformat(),
        "merged_prs": len(merged), "merged_pr_numbers": sorted(p["number"] for p in merged),
        "rework_prs": sorted(rework), "qa_fail_prs": sorted(qa_fail),
        "red_checks_on_main": red,
        "lead_time_median_hours": round(statistics.median(hours), 1) if hours else None,
    }


def summary(s):
    lead = "n/a" if s["lead_time_median_hours"] is None else f"{s['lead_time_median_hours']} h"
    return "\n".join([
        f"Learning signals {s['since']} to {s['until']}",
        f"- Merged PRs: {s['merged_prs']}",
        f"- PRs with {REWORK_COMMITS}+ fix commits after open: {len(s['rework_prs'])} {s['rework_prs']}",
        f"- QA FAIL verdicts: {len(s['qa_fail_prs'])} PRs {s['qa_fail_prs']}",
        f"- Red check runs on main: {s['red_checks_on_main']}",
        f"- Median lead time: {lead}",
    ])


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY"))
    ap.add_argument("--since")
    ap.add_argument("--until")
    ap.add_argument("--out", default="signals")
    a = ap.parse_args(argv)
    if not a.repo:
        ap.error("--repo or GITHUB_REPOSITORY is required")
    until = datetime.date.fromisoformat(a.until) if a.until else datetime.datetime.now(datetime.timezone.utc).date()
    since = datetime.date.fromisoformat(a.since) if a.since else until - datetime.timedelta(days=1)
    signals = collect(a.repo, since, until)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, f"{until.isoformat()}.json"), "w", encoding="utf-8") as f:
        json.dump(signals, f, indent=2)
        f.write("\n")
    print(summary(signals))
    return 0


if __name__ == "__main__":
    sys.exit(main())
