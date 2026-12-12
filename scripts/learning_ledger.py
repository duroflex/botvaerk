#!/usr/bin/env python3
"""Lessons ledger (learning/ledger/*.md): load the best lessons for a task, list lessons ready to promote.

Usage: learning_ledger.py select --role R --area A [--budget-words 2000]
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
    return (int(lesson.get("usefulness", 0)) + 1) * 0.5 ** (age / HALF_LIFE_DAYS)


def select(lessons, role, area, budget_words=2000, today=None):
    """Lessons for this role and area, best first, until the soft word budget is used (the last one may overshoot)."""
    today = today or datetime.date.today()
    fit = [l for l in lessons
           if l.get("status") not in ARCHIVED
           and l.get("role") in (role, "any") and l.get("area") in (area, "any")]
    chosen, words = [], 0
    for lesson in sorted(fit, key=lambda l: score(l, today), reverse=True):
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
    s.add_argument("--budget-words", type=int, default=2000)
    sub.add_parser("promote")
    a = ap.parse_args(argv)
    lessons = load()
    if a.cmd == "select":
        for l in select(lessons, a.role, a.area, a.budget_words):
            print(f"## {l['id']} ({l.get('status')}, seen {l.get('occurrences', 0)}x)\n{l['body']}\n")
    else:
        for l in to_promote(lessons):
            print(f"{l['id']}: seen {l['occurrences']}x, promote to a playbook rule or script check")
    return 0


if __name__ == "__main__":
    sys.exit(main())
