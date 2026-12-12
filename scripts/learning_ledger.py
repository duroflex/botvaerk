#!/usr/bin/env python3
"""Lessons ledger (learning/ledger/*.md): load the best lessons for a task, list lessons ready to promote.

Usage: learning_ledger.py select --role R --area A [--files F1,F2] [--failure-type T] [--budget-words 2000]
       learning_ledger.py promote
A lesson file has `key: value` front matter between `---` lines, then a free-text body. See learning/ledger/README.md.
"""
import argparse
import datetime
import glob
import os
import sys

LEDGER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "learning", "ledger")
ARCHIVED = ("reverted", "retired")
HALF_LIFE_DAYS = 90
PROMOTE_AT = 3


def parse(text):
    """(front matter dict, body); a file without front matter gives ({}, text)."""
    parts = text.split("---\n", 2)
    if len(parts) < 3 or parts[0].strip():
        return {}, text
    meta = {}
    for line in parts[1].splitlines():
        key, _, value = line.partition(":")
        if value:
            meta[key.strip()] = value.strip()
    return meta, parts[2].strip()


def load(directory=LEDGER):
    lessons = []
    for path in sorted(glob.glob(os.path.join(directory, "*.md"))):
        if os.path.basename(path) == "README.md":
            continue
        with open(path, encoding="utf-8") as f:
            meta, body = parse(f.read())
        if meta.get("id"):
            lessons.append({**meta, "body": body})
    return lessons


def score(lesson, today):
    age = max((today - datetime.date.fromisoformat(lesson["date"])).days, 0)
    return max(0, int(lesson.get("usefulness", 0)) + 1) * 0.5 ** (age / HALF_LIFE_DAYS)


def tags(value):
    """Tag set from a comma list or a list; empty for None."""
    items = value.split(",") if isinstance(value, str) else (value or [])
    return {t.strip().lower() for t in items if t.strip()}


def hits(lesson, filters):
    """(matching tag count, whether the lesson matches at all). A tag `any` matches but does not count."""
    count, matched = 0, False
    for key, wanted in filters.items():
        have = tags(lesson.get(key))
        if key == "files":
            n = sum(any(f == t or f.startswith(t.rstrip("/") + "/") for t in have) for f in wanted)
        else:
            n = len(have & wanted)
        count += n
        matched = matched or n > 0 or "any" in have
    return count, matched


def select(lessons, role=None, area=None, budget_words=2000, today=None, files=None, failure_type=None):
    """Lessons whose tags match any given filter, most matching tags first, then best score, then newest,
    until the soft word budget is used (the last one may overshoot)."""
    today = today or datetime.date.today()
    filters = {k: tags(v) for k, v in (("role", role), ("area", area), ("files", files), ("failure_type", failure_type))
               if tags(v)}
    ranked = []
    for l in lessons:
        count, matched = hits(l, filters)
        if l.get("status") not in ARCHIVED and matched:
            ranked.append(((count, score(l, today), l["date"]), l))
    chosen, words = [], 0
    for _, lesson in sorted(ranked, key=lambda r: r[0], reverse=True):
        if words >= budget_words:
            break
        chosen.append(lesson)
        words += len(lesson["body"].split())
    return chosen


def to_promote(lessons):
    return [l for l in lessons
            if l.get("status") not in ARCHIVED and int(l.get("occurrences", 0)) >= PROMOTE_AT and not l.get("promoted")]


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("select")
    s.add_argument("--role", required=True)
    s.add_argument("--area", required=True)
    s.add_argument("--files")
    s.add_argument("--failure-type")
    s.add_argument("--budget-words", type=int, default=2000)
    sub.add_parser("promote")
    a = ap.parse_args(argv)
    lessons = load()
    if a.cmd == "select":
        for l in select(lessons, a.role, a.area, a.budget_words, files=a.files, failure_type=a.failure_type):
            print(f"## {l['id']} ({l.get('status')}, seen {l.get('occurrences', 0)}x)\n{l['body']}\n")
    else:
        for l in to_promote(lessons):
            print(f"{l['id']}: seen {l['occurrences']}x, promote to a playbook rule or script check")
    return 0


if __name__ == "__main__":
    sys.exit(main())
