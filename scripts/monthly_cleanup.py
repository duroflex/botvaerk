#!/usr/bin/env python3
"""Monthly cleanup: open ONE issue "Monthly cleanup <YYYY-MM>" listing what is no longer needed. Standard library only.

Inputs are files written by the workflow (the toolkit commands run without a token): the JSON of
`run --only any.context-lint`, the text of `doctor`, and the text of `list` (registered check ids).
It adds waivers in .botvaerk/config.json that match no registered check, and scripts/*.py that nothing mentions.
Nothing is posted while an open issue labelled `cleanup` and titled "Monthly cleanup ..." exists.

Usage: monthly_cleanup.py --lint F --doctor F --checks F [--root DIR] [--dry-run]
Environment: GITHUB_REPOSITORY, GITHUB_TOKEN
"""
import argparse
import datetime
import fnmatch
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from botvaerk_gh import Api  # noqa: E402

LABEL = "cleanup"
PREFIX = "Monthly cleanup"


def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def lint_lines(raw):
    try:
        rows = json.loads(raw)
    except ValueError:
        return ["context lint produced no readable result: check the workflow log"] if raw.strip() else []
    return [f"`{x}` (dead path or stale phrase): delete or fix" for r in rows for x in r.get("findings", [])]


def doctor_lines(text):
    return [f"{l.strip()}: add the missing inventory row or delete the check" for l in text.splitlines()
            if re.search(r"\b(FAIL|MISSING|UNUSED|ORPHAN)\b", l)]


def waiver_lines(root, check_ids):
    try:
        waivers = json.loads(read(os.path.join(root, ".botvaerk", "config.json")) or "{}").get("waivers") or {}
    except ValueError:
        return []
    return [f"waiver `{p}` matches no check: delete it" for p in sorted(waivers)
            if not any(fnmatch.fnmatchcase(c, p) for c in check_ids)]


def script_lines(root):
    names = sorted(n for n in os.listdir(os.path.join(root, "scripts")) if n.endswith(".py") and not n.startswith(("test_", "_"))) \
        if os.path.isdir(os.path.join(root, "scripts")) else []
    out = []
    for n in names:
        hit = subprocess.run(["git", "-C", root, "grep", "-lF", "--", n, "--", ":!scripts/" + n, ":!scripts/test_" + n],
                             capture_output=True, text=True).stdout.strip()
        if not hit:
            out.append(f"`scripts/{n}` is mentioned nowhere: delete it, or merge it into the script that uses it")
    return out


def render(sections):
    body = [f"Written by `scripts/monthly_cleanup.py`. Each line says delete or merge; the rest follows `factory/references/clean-code.md`.", ""]
    for title, lines in sections:
        body += [f"### {title}"] + ([f"- {l}" for l in lines] or ["Nothing to remove."]) + [""]
    return "\n".join(body)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--lint", default="")
    ap.add_argument("--doctor", default="")
    ap.add_argument("--checks", default="")
    ap.add_argument("--root", default=".")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    repo, token = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
    if not repo or not token:
        print("::error::GITHUB_REPOSITORY and GITHUB_TOKEN are required")
        return 2
    month = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m")
    api = Api(repo, token, dry_run=a.dry_run)
    if any(i["title"].startswith(PREFIX) and "pull_request" not in i for i in api.paginate(f"issues?state=open&labels={LABEL}")):
        print("an open monthly cleanup issue exists; nothing to do")
        return 0
    check_ids = [l.split("\t")[0] for l in read(a.checks).splitlines() if l.strip()]
    sections = [("Dead paths and stale phrases", lint_lines(read(a.lint))),
                ("Checks without an inventory row, other doctor findings", doctor_lines(read(a.doctor))),
                ("Obsolete waivers", waiver_lines(a.root, check_ids)),
                ("Scripts nothing calls", script_lines(a.root))]
    body = render(sections)
    print(body)
    api.post("labels", {"name": LABEL, "color": "c5def5"})
    api.post("issues", {"title": f"{PREFIX} {month}", "labels": [LABEL], "body": body})
    return 0


if __name__ == "__main__":
    sys.exit(main())
