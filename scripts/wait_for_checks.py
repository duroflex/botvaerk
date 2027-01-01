#!/usr/bin/env python3
"""Wait for all checks of a commit to finish, without spending model tokens.

Usage: python3 scripts/wait_for_checks.py --repo owner/name --ref <sha or branch> [--interval 60 --timeout 7200]
Run it ONCE, in the background. It sleeps between REST calls itself (the forge, on the `gh` CLI; REST only) and prints one final line:
  checks: all green | checks: failed: <names> | checks: timeout
Exit 0 = all green, 1 = failed, 2 = timeout.
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "toolkit"))
from botvaerk_forge import ForgeError, open_forge  # noqa: E402

PENDING = {"queued", "in_progress", "waiting", "pending", "requested"}
GOOD = {"success", "neutral", "skipped"}


def decide(check_runs, statuses):
    """Return ('pending'|'green'|'failed', failed_names). Pure: takes the REST lists, no I/O."""
    failed, pending = [], False
    for r in check_runs:
        if r.get("status") != "completed":
            pending = True
        elif r.get("conclusion") not in GOOD:
            failed.append(r.get("name", "?"))
    for s in statuses:
        state = s.get("state")
        if state in PENDING:
            pending = True
        elif state != "success":
            failed.append(s.get("context", "?"))
    if failed:
        return "failed", sorted(set(failed))  # a failure is final, even while others still run
    return ("pending" if pending else "green"), []


def fetch(ref, forge):
    return forge.commit_check_runs(ref), forge.commit_statuses(ref)


def wait(repo, ref, interval=60, timeout=7200, forge=None, sleep=time.sleep, clock=time.monotonic):
    """Poll until done. Returns the exit code and prints the one final line."""
    forge = forge or open_forge(repo)
    end = clock() + timeout
    while True:
        try:
            runs, statuses = fetch(ref, forge)
            verdict, names = decide(runs, statuses)
        except (ForgeError, ValueError, OSError):
            verdict, names = "pending", []  # a transient API error is not a verdict; try again
        # a commit with no checks yet is not green: wait until at least one exists
        if verdict == "green" and not runs and not statuses:
            verdict = "pending"
        if verdict == "green":
            print("checks: all green")
            return 0
        if verdict == "failed":
            print("checks: failed: " + ", ".join(names))
            return 1
        if clock() + interval > end:
            print("checks: timeout")
            return 2
        sleep(interval)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--repo", required=True)
    p.add_argument("--ref", required=True)
    p.add_argument("--interval", type=int, default=60)
    p.add_argument("--timeout", type=int, default=7200)
    a = p.parse_args(argv)
    return wait(a.repo, a.ref, a.interval, a.timeout)


if __name__ == "__main__":
    sys.exit(main())
