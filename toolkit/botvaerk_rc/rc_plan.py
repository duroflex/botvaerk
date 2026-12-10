#!/usr/bin/env python3
"""Plan an rc build: validate the rc branch name and the part specs, pin the commit. Standard library only.

Run by rc-build.yml before anything executes rc code. Refuses (exit 1) a ref that is not `rc/<yyyy-mm-dd>` with a real
date and a part list that is not valid (see rc_publish.parse_parts; every part needs a `command`), so nothing downstream sees an unchecked name.
Resolves the branch head through the REST API to a commit SHA, so every later job builds that one commit.

Usage: python3 -m botvaerk_rc.rc_plan --ref rc/2026-12-10 [--parts JSON]
Writes `ref`, `sha`, `parts` (compact JSON) and `has_parts` to $GITHUB_OUTPUT when it is set, else to stdout.
Env: GH_TOKEN, GH_REPO (used by gh).
"""
import argparse
import json
import os
import re
import sys

from .gh_rest import ApiError, GhApi
from .rc_publish import parse_parts, parse_ref

SHA_RE = re.compile(r"[0-9a-f]{40}")


def plan(api, ref, parts_text):
    """Returns {"ref","sha","parts","has_parts"}. Raises ValueError (bad input) or ApiError (cannot resolve)."""
    if not parse_ref(ref):
        raise ValueError(f"'{ref}' is not an rc/<yyyy-mm-dd> branch with a real date")
    parts = parse_parts(parts_text)
    try:
        sha = api.get(f"repos/{{repo}}/git/ref/heads/{ref}")["object"]["sha"]
    except (KeyError, TypeError):
        raise ApiError(0, f"unexpected answer when resolving {ref}") from None
    if not isinstance(sha, str) or not SHA_RE.fullmatch(sha):
        raise ApiError(0, f"{ref} resolved to '{sha}', not a commit SHA")
    return {"ref": ref, "sha": sha, "parts": json.dumps(parts, separators=(",", ":")),
            "has_parts": "true" if parts else "false"}


def main(argv=None, api=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--ref", required=True)
    p.add_argument("--parts", default="[]")
    a = p.parse_args(argv)
    try:
        out = plan(api or GhApi(), a.ref, a.parts)
    except (ValueError, ApiError) as e:
        print(f"::error::{e}" if os.environ.get("GITHUB_OUTPUT") else f"FAILED: {e}", file=sys.stderr)
        return 1
    lines = "".join(f"{k}={v}\n" for k, v in out.items())
    target = os.environ.get("GITHUB_OUTPUT")
    if target:
        with open(target, "a", encoding="utf-8") as f:
            f.write(lines)
    print(lines, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
