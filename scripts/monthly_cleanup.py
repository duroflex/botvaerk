#!/usr/bin/env python3
"""Monthly cleanup: open ONE issue "Monthly cleanup <YYYY-MM>" listing what is no longer needed. Standard library only.

Inputs are files written by the workflow (the toolkit commands run without a token): the JSON of
`run --only any.context-lint`, the JSON of `doctor`, and the text of `list` (registered check ids). Each has a
`<file>.rc` with the exit code. A tool that failed, or wrote nothing readable, shows as "Not checked, see the
workflow log", never as "Nothing to remove".
Sections: lint findings, doctor failures (inventory steps without a registered check, bad parts, undeclared stages),
waivers in .botvaerk/config.json that match no registered check id and no inventory step id, and scripts/*.py that
nothing names. It does not look for checks that have no inventory row.
Skipped while an open issue labelled `cleanup` and titled "Monthly cleanup ..." exists, or one titled for this month exists.

Usage: monthly_cleanup.py --lint F --doctor F --checks F [--inventory DIR] [--root DIR] [--dry-run]
Environment: GITHUB_REPOSITORY, GITHUB_TOKEN
"""
import argparse
import datetime
import fnmatch
import glob
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from botvaerk_gh import Api  # noqa: E402

LABEL = "cleanup"
PREFIX = "Monthly cleanup"
MAX_BODY = 60000
NOT_CHECKED = "Not checked, see the workflow log."
INVENTORY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "toolkit", "data", "inventory.d")


def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return ""


def tool_output(path):
    """The tool's stdout, or None when it failed (exit code not 0 or 1, no .rc file) or wrote nothing."""
    text = read(path)
    return text if text.strip() and read(path + ".rc").strip() in ("0", "1") else None


def safe(text):
    """Finding text goes into a public issue: no backticks, tags, mentions, issue refs or live links."""
    s = " ".join(str(text).split()).replace("`", "'").replace("<", "&lt;").replace(">", "&gt;")
    s = s.replace("@", "@\u200b").replace("#", "#\u200b").replace("://", "\u200b://").replace("](", "]\u200b(")
    return s[:300] + ("..." if len(s) > 300 else "")


def json_findings(raw, only_fail=False):
    try:
        rows = json.loads(raw)
        return [x for r in rows if not only_fail or r.get("status") == "FAIL" for x in r.get("findings", [])]
    except (ValueError, AttributeError, TypeError):
        return None


def lint_lines(raw):
    found = json_findings(raw) if raw else None
    return None if found is None else [f"`{safe(x)}` (dead path or stale phrase): delete or fix" for x in found]


def doctor_lines(raw):
    found = json_findings(raw, only_fail=True) if raw else None
    return None if found is None else [f"`{safe(x)}`: add the check or an owner waiver, or fix the manifest" for x in found]


def step_ids(inventory):
    ids = set()
    for p in glob.glob(os.path.join(inventory, "*.json")):
        try:
            ids.add(json.loads(read(p))["id"])
        except (ValueError, KeyError, TypeError):
            pass
    return ids


def waiver_lines(root, check_ids, inventory):
    """A waiver is live when doctor would use it: it matches a registered check id or an inventory step id."""
    known = set(check_ids) | step_ids(inventory)
    if not check_ids or not known:
        return None
    try:
        waivers = json.loads(read(os.path.join(root, ".botvaerk", "config.json")) or "{}").get("waivers") or {}
    except (ValueError, AttributeError):
        return None
    return [f"waiver `{safe(p)}` matches no check or inventory step: delete it" for p in sorted(waivers)
            if not any(fnmatch.fnmatchcase(k, p) for k in known)]


def script_lines(root):
    d = os.path.join(root, "scripts")
    names = sorted(n for n in os.listdir(d) if n.endswith(".py") and not n.startswith(("test_", "_"))) if os.path.isdir(d) else []
    ls = subprocess.run(["git", "-C", root, "ls-files", "-z"], capture_output=True, text=True)
    if ls.returncode != 0:
        return None
    files = [f for f in ls.stdout.split("\0") if f]
    texts = {f: read(os.path.join(root, f)) for f in files}
    out = []
    for n in names:
        m = re.escape(n[:-3])
        use = re.compile(rf"(?<![\w.-]){re.escape(n)}(?!\w)|\bimport\s+(?:[\w.]+\s*,\s*)*{m}\b|\bfrom\s+{m}\s+import\b")
        if not any(use.search(t) for f, t in texts.items() if f not in (f"scripts/{n}", f"scripts/test_{n}")):
            out.append(f"`scripts/{safe(n)}` is named nowhere: delete it, or merge it into the script that uses it")
    return out


def render(sections):
    body = ["Written by `scripts/monthly_cleanup.py`. Each line says delete or merge; the rest follows `factory/references/clean-code.md`.", ""]
    for title, lines in sections:
        shown = [NOT_CHECKED] if lines is None else [f"- {l}" for l in lines] or ["Nothing to remove."]
        body += [f"### {title}"] + shown + [""]
    text = "\n".join(body)
    if len(text) <= MAX_BODY:
        return text
    cut = text[:MAX_BODY - 200].rsplit("\n", 1)[0]
    return cut + f"\n\n... {text[len(cut):].count(chr(10) + '- ')} more, see log"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--lint", default="")
    ap.add_argument("--doctor", default="")
    ap.add_argument("--checks", default="")
    ap.add_argument("--inventory", default=INVENTORY)
    ap.add_argument("--root", default=".")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    repo, token = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
    if not repo or not token:
        print("::error::GITHUB_REPOSITORY and GITHUB_TOKEN are required")
        return 2
    month = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m")
    title = f"{PREFIX} {month}"
    api = Api(repo, token, dry_run=a.dry_run)
    for i in api.paginate(f"issues?state=all&labels={LABEL}"):
        if "pull_request" not in i and i["title"].startswith(PREFIX) and (i.get("state", "open") == "open" or i["title"] == title):
            print(f"issue '{i['title']}' exists; nothing to do")
            return 0
    checks = tool_output(a.checks)
    check_ids = [l.split("\t")[0] for l in checks.splitlines() if l.strip()] if checks else []
    sections = [("Dead paths and stale phrases", lint_lines(tool_output(a.lint))),
                ("Doctor failures (for example inventory steps without a registered check)", doctor_lines(tool_output(a.doctor))),
                ("Obsolete waivers", waiver_lines(a.root, check_ids, a.inventory)),
                ("Scripts nothing calls", script_lines(a.root))]
    body = render(sections)
    print(body)
    try:
        api.post("labels", {"name": LABEL, "color": "c5def5"})
    except Exception as e:  # an existing label is not an error (Api returns None for it); anything else must not stop the issue
        print(f"::warning::could not create label {LABEL}: {e}")
    api.post("issues", {"title": title, "labels": [LABEL], "body": body})
    return 0


if __name__ == "__main__":
    sys.exit(main())
