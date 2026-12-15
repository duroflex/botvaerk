"""CLI: `python3 -m botvaerk_release report --repo owner/name --prs 1,2,3 [--config .botvaerk/config.json]` prints the Markdown report.

Read-only. Token: GITHUB_TOKEN or GH_TOKEN (else `gh auth token`)."""
import argparse
import os
import subprocess
import sys

from botvaerk_forge import HttpApi
from botvaerk_gate.gh_rest import ApiError

from . import gather, load_config, render


def token():
    t = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if t:
        return t
    try:
        return subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("command", choices=["report"])
    ap.add_argument("--repo", required=True, help="owner/name")
    ap.add_argument("--prs", required=True, help="comma separated PR numbers")
    ap.add_argument("--config", help="JSON file with a `release_report` key (default: built-in defaults)")
    a = ap.parse_args(argv)
    try:
        numbers = [int(p) for p in a.prs.replace(" ", "").split(",") if p]
        cfg = load_config(a.config)
    except (ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    tok = token()
    if not tok:
        print("error: set GITHUB_TOKEN (or sign in with gh)", file=sys.stderr)
        return 2
    try:
        print(render(gather(HttpApi(tok, a.repo, dry_run=True), numbers, cfg), cfg))
    except ApiError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
