#!/usr/bin/env python3
"""Check a pull request description against the Botvaerk PR rules.

Input (environment variables, so no shell quoting problems):
  HEAD_REF   head branch, e.g. claude/feat-42-scripts-hooks-audit
  PR_BODY    PR description
Checks:
  1. Branch names an issue N  ->  body has 'Closes|Fixes|Resolves #N' (same N, no other).
  2. Body has a verification block: a heading or line containing 'verified' / 'verification' /
     'evidence' followed by a non-empty fenced block (real run output) or at least one non-empty line.
Dependabot branches pass. Exit 0 = pass, 1 = fail.
"""
import os
import re
import sys

CLOSE = re.compile(r"\b(?:close[sd]?|fix(?:es|ed)?|resolve[sd]?):?\s+#(\d+)", re.I)
BRANCH = re.compile(r"^claude/[a-z]+-(\d+)-")
HEADING = re.compile(r"^\s*(?:#{1,6}\s*)?\**[^\n]*\b(verified|verification|evidence)\b[^\n]*$", re.I)


def evidence_ok(body):
    lines = body.splitlines()
    for i, line in enumerate(lines):
        if not HEADING.match(line):
            continue
        rest = [l for l in lines[i + 1:]]
        # stop at the next markdown heading
        section = []
        for l in rest:
            if re.match(r"^\s*#{1,6}\s", l):
                break
            section.append(l)
        text = [l for l in section if l.strip() and not l.strip().startswith(("```", "~~~"))]
        if text:
            return True
    return False


def check(head_ref, body):
    errs = []
    if head_ref.startswith("dependabot/"):
        return errs
    closed = sorted(set(CLOSE.findall(body)))
    m = BRANCH.match(head_ref)
    if m:
        n = m.group(1)
        if n not in closed:
            errs.append(f"branch names issue #{n}, so the PR description must contain 'Closes #{n}'")
        errs += [f"PR closes #{o} but the branch names #{n}; one PR closes one issue" for o in closed if o != n]
    if not evidence_ok(body):
        errs.append("PR description needs a 'How it was verified' section with real run output (pasted test or command output)")
    return errs


def main():
    errs = check(os.environ.get("HEAD_REF", ""), os.environ.get("PR_BODY", ""))
    for e in errs:
        print(f"::error title=PR description::{e}")
    if not errs:
        print("ok: PR description")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
