#!/usr/bin/env python3
"""Live PR state as ONE stamped line, so nobody reports "waiting on you" from memory.

Usage: pr_state.py <owner/repo> <n>                       prints: PR 7 state=open draft=false mergeable=clean checks=green at=2026-12-12T09:00:00Z
       pr_state.py --max-age 300 --check "<line>"        exits 1 when the line is older than --max-age seconds (or has no stamp)
Relays forward a state line only when this check passes. Needs the `gh` CLI, signed in.
"""
import argparse
import datetime
import json
import re
import subprocess
import sys

STAMP = "%Y-%m-%dT%H:%M:%SZ"
RED = ("failure", "timed_out", "cancelled", "action_required")


def gh_api(path):
    return json.loads(subprocess.run(["gh", "api", path], check=True, capture_output=True, text=True).stdout)


def latest_per_name(runs):
    """The newest run (by started_at, then id) of each check name; earlier runs were superseded."""
    newest = {}
    for r in runs:
        key = (r.get("started_at") or "", r.get("id") or 0)
        if r.get("name") not in newest or key > newest[r.get("name")][0]:
            newest[r.get("name")] = (key, r)
    return [r for _, r in newest.values()]


def checks_state(runs):
    runs = latest_per_name(runs)
    if any(r.get("conclusion") in RED for r in runs):
        return "red"
    if not runs or any(r.get("status") != "completed" for r in runs):
        return "pending"
    return "green"


def state_line(repo, number, gh=gh_api, now=None):
    pr = gh(f"repos/{repo}/pulls/{number}")
    runs = gh(f"repos/{repo}/commits/{pr['head']['sha']}/check-runs?per_page=100")["check_runs"]
    state = "merged" if pr.get("merged_at") else pr["state"]
    stamp = (now or datetime.datetime.now(datetime.timezone.utc)).strftime(STAMP)
    return (f"PR {number} state={state} draft={str(bool(pr.get('draft'))).lower()} "
            f"mergeable={pr.get('mergeable_state') or 'unknown'} checks={checks_state(runs)} at={stamp}")


def is_fresh(line, max_age, now=None):
    m = re.search(r"\bat=(\S+)$", line.strip())
    try:
        at = datetime.datetime.strptime(m.group(1), STAMP).replace(tzinfo=datetime.timezone.utc)
    except (AttributeError, ValueError):
        return False
    return 0 <= ((now or datetime.datetime.now(datetime.timezone.utc)) - at).total_seconds() <= max_age


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("repo", nargs="?")
    ap.add_argument("number", nargs="?", type=int)
    ap.add_argument("--max-age", type=int, default=300)
    ap.add_argument("--check", metavar="LINE")
    a = ap.parse_args(argv)
    if a.check is not None:
        if is_fresh(a.check, a.max_age):
            return 0
        print(f"stale or unstamped (older than {a.max_age}s): run pr_state.py again", file=sys.stderr)
        return 1
    if not a.repo or a.number is None:
        ap.error("repo and number are required")
    print(state_line(a.repo, a.number))
    return 0


if __name__ == "__main__":
    sys.exit(main())
