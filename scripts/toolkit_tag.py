#!/usr/bin/env python3
"""Create the git tag toolkit-v<version> (called by .github/workflows/toolkit-tag.yml).

Usage: toolkit_tag.py --repo OWNER/NAME --version-file toolkit/VERSION --sha COMMIT [--gh gh]

Looks the tag up through `gh api`, which prints an error body on stdout and the status on stderr, so only the exit
code and the HTTP status tell the cases apart:
  - 404                        -> the tag is missing: create it at --sha
  - found, commit == --sha     -> nothing to do (exit 0)
  - found, commit != --sha     -> fail; a tag is never moved or deleted
  - any other error            -> fail (never guess "missing")
An annotated tag object is followed to the commit it points at; any other object type fails.
"""
import argparse
import json
import re
import subprocess
import sys

VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")


class Failure(Exception):
    pass


def gh_get(gh, path):
    """Return ('ok', json) | ('missing', None); raise Failure on any other outcome."""
    r = subprocess.run([gh, "api", path], capture_output=True, text=True)
    if r.returncode == 0:
        try:
            return "ok", json.loads(r.stdout)
        except ValueError:
            raise Failure(f"unreadable answer for {path}: {r.stdout[:200]!r}")
    if "HTTP 404" in r.stderr:
        return "missing", None
    raise Failure(f"gh api {path} failed (exit {r.returncode}): {(r.stderr or r.stdout).strip()[:300]}")


def resolve_commit(gh, repo, obj):
    """The commit sha an object of a ref points at; follows annotated tag objects (max 5 levels)."""
    for _ in range(5):
        kind, sha = obj.get("type"), obj.get("sha")
        if kind == "commit":
            return sha
        if kind != "tag":
            raise Failure(f"tag points at a {kind!r} object, not a commit")
        state, tag = gh_get(gh, f"repos/{repo}/git/tags/{sha}")
        if state != "ok":
            raise Failure(f"annotated tag object {sha} not found")
        obj = tag.get("object") or {}
    raise Failure("annotated tag chain too deep")


def run(repo, version_file, sha, gh="gh", out=print):
    with open(version_file) as f:
        version = "".join(f.read().split())
    if not VERSION_RE.match(version):
        raise Failure(f"{version_file} must be MAJOR.MINOR.PATCH, got: {version}")
    if not SHA_RE.match(sha or ""):
        raise Failure(f"--sha must be a full 40-hex commit sha, got: {sha}")
    tag = f"toolkit-v{version}"
    state, ref = gh_get(gh, f"repos/{repo}/git/ref/tags/{tag}")
    if state == "ok":
        existing = resolve_commit(gh, repo, ref.get("object") or {})
        if existing == sha:
            out(f"Tag {tag} already points at {sha}; nothing to do.")
            return
        raise Failure(f"Tag {tag} already exists at {existing}, not {sha}. Tags are never moved; bump toolkit/VERSION to a new version.")
    r = subprocess.run([gh, "api", f"repos/{repo}/git/refs", "-f", f"ref=refs/tags/{tag}", "-f", f"sha={sha}"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise Failure(f"creating {tag} failed: {(r.stderr or r.stdout).strip()[:300]}")
    out(f"Created {tag} at {sha}")


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--repo", required=True)
    p.add_argument("--version-file", required=True)
    p.add_argument("--sha", required=True)
    p.add_argument("--gh", default="gh")
    a = p.parse_args(argv)
    try:
        run(a.repo, a.version_file, a.sha, a.gh)
    except (Failure, OSError) as e:
        print(f"::error::{e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
