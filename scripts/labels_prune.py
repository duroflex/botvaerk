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
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "toolkit"))
from botvaerk_forge.path_api import Api  # noqa: E402
from botvaerk_checks.lib import labels as lib  # noqa: E402


def unlisted(api, entries):
    """[(name, open issue/PR count)] of the repo labels not allowed."""
    names = [x["name"] for x in api.paginate("labels")]
    return [(n, len(api.paginate(f"issues?state=open&labels={urllib.parse.quote(n, safe='')}")))
            for n in names if not lib.is_allowed(n, entries)]


def main(argv=None, env=os.environ, out=sys.stdout, api=None):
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
    api = api or Api(a.repo, env.get("GITHUB_TOKEN") or env.get("GH_TOKEN"), dry_run=not a.apply)
    try:
        found = unlisted(api, entries)
        for name, n in found:
            print(f"{'delete' if a.apply else 'not allowed'}: {name} ({n} open)", file=out)
            if a.apply:
                api.delete(f"labels/{urllib.parse.quote(name, safe='')}")
    except urllib.error.HTTPError as e:
        print(f"::error::GitHub API error {e.code} {e.reason}: {e.url}", file=out)
        return 3
    except urllib.error.URLError as e:
        print(f"::error::GitHub API unreachable: {e.reason}", file=out)
        return 3
    print(f"{len(found)} label(s) not on the list", file=out)
    return 1 if a.check and found else 0


if __name__ == "__main__":
    sys.exit(main())
