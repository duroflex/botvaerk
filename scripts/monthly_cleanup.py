#!/usr/bin/env python3
"""Monthly cleanup: open ONE issue "Monthly cleanup <YYYY-MM>" with the context-lint findings (dead paths, stale phrases).

Input: the JSON of `run --only any.context-lint` plus `<file>.rc` (exit code). A tool that failed or wrote nothing
shows as "Not checked, see the workflow log", never as "Nothing to remove". Skipped while an open issue titled
"Monthly cleanup ..." (label `cleanup`) exists, or one titled for this month (even closed).
Usage: monthly_cleanup.py --lint FILE [--dry-run]    Environment: GITHUB_REPOSITORY, GITHUB_TOKEN
"""
import argparse
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "toolkit"))
from botvaerk_forge.path_api import Api  # noqa: E402
from stage_bot import ensure_label  # noqa: E402

LABEL = "cleanup"
PREFIX = "Monthly cleanup"
MAX_BODY = 60000
NOT_CHECKED = "Not checked, see the workflow log."


def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return ""


def safe(text):
    """Finding text goes into a public issue: no backticks, tags, mentions, issue refs or live links."""
    s = " ".join(str(text).split()).replace("`", "'").replace("<", "&lt;").replace(">", "&gt;")
    s = s.replace("@", "@\u200b").replace("#", "#\u200b").replace("://", "\u200b://").replace("](", "]\u200b(")
    return s[:300] + ("..." if len(s) > 300 else "")


def lint_lines(path):
    """List of issue lines, or None when not checked (tool failed, no output, bad JSON, or all rows SKIP: then the reason)."""
    raw = read(path)
    if not raw.strip() or read(path + ".rc").strip() not in ("0", "1"):
        return None
    try:
        rows = json.loads(raw)
        found = [x for r in rows if r.get("status") == "FAIL" for x in r.get("findings", [])]
        skipped = [x for r in rows if r.get("status") == "SKIP" for x in r.get("findings", [])]
    except (ValueError, AttributeError, TypeError):
        return None
    if not found and skipped:
        return "Not checked: " + safe("; ".join(skipped))
    return [f"`{safe(x)}`: delete or fix" for x in found]


def render(lines):
    """(full body, body for the issue): the issue body is cut below MAX_BODY with a count."""
    head = ("Written by `scripts/monthly_cleanup.py`: dead paths and stale phrases from context-lint. "
            "Follow `plugins/botvaerk/skills/factory/references/clean-code.md` in the Botværk plugin.\n"
            "Also ask of every workflow, script, check, label and doc: who uses it? If nobody, delete or disable it.\n\n")
    if lines is None or isinstance(lines, str):
        full = head + (lines or NOT_CHECKED)
    else:
        full = head + ("\n".join(f"- {l}" for l in lines) or "Nothing to remove.")
    if len(full) < MAX_BODY:
        return full, full
    kept = full[:MAX_BODY - 100].rsplit("\n", 1)[0]
    return full, f"{kept}\n... {len(lines) - kept.count(chr(10) + '- ')} more, see log"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--lint", default="")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    repo, token = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
    if not repo or not token:
        print("::error::GITHUB_REPOSITORY and GITHUB_TOKEN are required")
        return 2
    title = f"{PREFIX} {datetime.datetime.now(datetime.timezone.utc):%Y-%m}"
    api = Api(repo, token, dry_run=a.dry_run)
    for i in api.paginate(f"issues?state=all&labels={LABEL}"):
        if "pull_request" not in i and i["title"].startswith(PREFIX) and (i.get("state", "open") == "open" or i["title"] == title):
            print(f"issue '{i['title']}' exists; nothing to do")
            return 0
    full, body = render(lint_lines(a.lint))
    print(full)  # the log always has the whole body, so "see log" is true
    ensure_label(api, LABEL, "c5def5")
    api.post("issues", {"title": title, "labels": [LABEL], "body": body})
    return 0


if __name__ == "__main__":
    sys.exit(main())
