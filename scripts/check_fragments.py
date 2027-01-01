#!/usr/bin/env python3
"""Check changelog fragments and the changelog rules for a pull request.

Environment (all optional outside a PR):
  FRAGMENTS_DIR  default changelog.d
  HEAD_REF       head branch, e.g. claude/feat-49-changelog-fragments
  BASE_REF       base branch, default main
  PR_LABELS      comma separated labels
  CHANGED_FILES  newline separated changed files; default: git diff --name-only origin/$BASE_REF...HEAD
Checks:
  1. Every fragment (changelog.d/*.md except README.md) is named <issue>-<topic>.md or
     legacy-<n>-<topic>.md (lowercase, digits, hyphens) and is not empty.
  2. With HEAD_REF: a PR must not edit CHANGELOG.md unless its branch is a release branch
     (claude/<type>-[<issue>-]release-...) or carries the label changelog-edit (owner-approved exception).
  3. With HEAD_REF naming issue N, the PR adds a fragment changelog.d/N-*.md, unless the branch
     type is docs or the PR has the label no-changelog. Branches without an issue number and
     dependabot branches pass; release branches need no fragment.
Exit 0 = pass, 1 = fail.
"""
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "toolkit"))
from botvaerk_forge import ci  # noqa: E402

NAME = re.compile(r"^(?:\d+|legacy-\d+)-[a-z0-9]+(?:-[a-z0-9]+)*\.md$")
BRANCH = re.compile(r"^claude/([a-z]+)-(?:(\d+)-)?(.*)$")
RELEASE = re.compile(r"^claude/[a-z]+-(?:\d+-)?release(?:-|$)")


def check_dir(directory):
    errors = []
    if not os.path.isdir(directory):
        return errors
    for n in sorted(os.listdir(directory)):
        if not n.endswith(".md") and n != ".gitkeep":
            errors.append(f"{directory}/{n}: fragments are .md files")
        if not n.endswith(".md") or n == "README.md":
            continue
        if not NAME.match(n):
            errors.append(f"{directory}/{n}: name must be <issue>-<topic>.md or legacy-<n>-<topic>.md")
        with open(os.path.join(directory, n), encoding="utf-8") as f:
            if not f.read().strip():
                errors.append(f"{directory}/{n}: fragment is empty")
    return errors


def check_pr(head_ref, labels, changed, directory):
    if not head_ref or head_ref.startswith("dependabot/"):
        return []
    m = BRANCH.match(head_ref)
    release = bool(RELEASE.match(head_ref))
    errors = []
    # a PR from main itself carries CHANGELOG.md from the release
    if "CHANGELOG.md" in changed and not release and head_ref != "main" and "changelog-edit" not in labels:
        errors.append("CHANGELOG.md is edited only on a release branch; add a fragment in changelog.d/ instead")
    if not m or release:
        return errors
    typ, issue = m.group(1), m.group(2)
    if issue and typ != "docs" and "no-changelog" not in labels:
        prefix = f"changelog.d/{issue}-"
        if not any(c.startswith(prefix) and c.endswith(".md") for c in changed):
            errors.append(f"branch names issue #{issue} but the PR adds no fragment changelog.d/{issue}-<topic>.md")
    return errors


def changed_files(base_ref):
    env = os.environ.get("CHANGED_FILES")
    if env is not None:
        return [l.strip() for l in env.splitlines() if l.strip()]
    r = subprocess.run(["git", "diff", "--name-only", f"origin/{base_ref}...HEAD"], capture_output=True, text=True)
    return r.stdout.split() if r.returncode == 0 else []


def main():
    directory = os.environ.get("FRAGMENTS_DIR", "changelog.d")
    head_ref = os.environ.get("HEAD_REF", "")
    labels = {l.strip() for l in os.environ.get("PR_LABELS", "").split(",") if l.strip()}
    errors = check_dir(directory)
    if head_ref:
        errors += check_pr(head_ref, labels, changed_files(os.environ.get("BASE_REF", "main")), directory)
    for e in errors:
        ci.error(e, title="changelog fragments")
    if not errors:
        print("ok: changelog fragments")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
