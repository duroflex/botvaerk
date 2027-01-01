#!/usr/bin/env python3
"""List or delete repository labels that are not on the allowed list `.botvaerk/labels.json`. Standard library only.

  --dry-run (default)  list every repo label not on the list, with its open issue/PR count; deletes nothing
  --apply              delete them
  --check              exit 1 if any exist (deletes nothing)
Environment: GITHUB_REPOSITORY (or --repo), GITHUB_TOKEN (or GH_TOKEN). Exit 2 on a missing or invalid list, 3 on a GitHub API error.
"""
import argparse
import os
import sys
import urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "toolkit"))
from botvaerk_forge import ForgeError, open_forge  # noqa: E402
from botvaerk_checks.lib import labels as lib  # noqa: E402


def unlisted(forge, entries):
    """[(name, open issue/PR count)] of the repo labels not allowed."""
    names = [x["name"] for x in forge.list_labels()]
    return [(n, len(forge.list_issues("open", n)))
            for n in names if not lib.is_allowed(n, entries)]


def main(argv=None, env=os.environ, out=sys.stdout, forge=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="list only (default)")
    mode.add_argument("--apply", action="store_true", help="delete the labels")
    mode.add_argument("--check", action="store_true", help="exit 1 if any exist")
    p.add_argument("--repo", default=env.get("GITHUB_REPOSITORY"))
    p.add_argument("--file", default=os.path.join(HERE, "..", lib.PATH))
    a = p.parse_args(argv)
    try:
        with open(a.file, encoding="utf-8") as f:
            entries, errors = lib.parse(f.read())
    except OSError as e:
        entries, errors = [], [str(e)]
    if errors:
        print("\n".join(f"::error::{e}" for e in errors), file=out)
        return 2
    # no token must stay a refused call, never a fall back to another sign-in
    forge = forge or open_forge(a.repo, env.get("GITHUB_TOKEN") or env.get("GH_TOKEN") or "none", not a.apply)
    try:
        found = unlisted(forge, entries)
        for name, n in found:
            print(f"{'delete' if a.apply else 'not allowed'}: {name} ({n} open)", file=out)
            if a.apply:
                forge.delete_label(name)
    except ForgeError as e:
        print(f"::error::GitHub API error {e.status} {e.reason}: {e.url}" if e.reason else f"::error::{e}", file=out)
        return 3
    except urllib.error.URLError as e:
        print(f"::error::GitHub API unreachable: {e.reason}", file=out)
        return 3
    print(f"{len(found)} label(s) not on the list", file=out)
    return 1 if a.check and found else 0


if __name__ == "__main__":
    sys.exit(main())
