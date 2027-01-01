"""CLI: `python3 -m botvaerk_release report --repo owner/name --prs 1,2,3 [--config .botvaerk/config.json]` prints the Markdown report.

Read-only. Token: GITHUB_TOKEN or GH_TOKEN (else `gh auth token`)."""
import argparse
import sys

from botvaerk_forge import ForgeError, ci, login_token, open_forge

from . import gather, load_config, render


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
    tok = login_token()
    if not tok:
        print(f"error: set {ci.var('token')} (or sign in with gh)", file=sys.stderr)
        return 2
    try:
        print(render(gather(open_forge(a.repo, tok, dry_run=True), numbers, cfg), cfg))
    except ForgeError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
