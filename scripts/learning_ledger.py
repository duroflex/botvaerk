#!/usr/bin/env python3
"""Lessons ledger (learning/ledger/*.md): load the best lessons for a task, list lessons ready to promote.

Usage: learning_ledger.py select --role R --area A [--files F1,F2] [--failure-type T] [--budget-words 2000]
       learning_ledger.py record --id ID --role R --area A [--files F] --trigger {qa-fail,ci-red,correction}
                                 --class {lesson,check} --what W --why Y --next N
       learning_ledger.py promote
       learning_ledger.py repeat-rate [--since YYYY-MM-DD]
A lesson file has `key: value` front matter between `---` lines, then a free-text body. See learning/ledger/README.md.
"""
import argparse
import datetime
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LEDGER = os.path.join(HERE, "..", "learning", "ledger")
MISSES = os.path.join(HERE, "..", "learning", "misses.jsonl")
ID_RE = re.compile(r"[a-z0-9][a-z0-9-]*")
MIN_NEXT_WORDS = 4
FILLERS = ("be careful next time", "be more careful next time", "double check everything again",
           "pay more attention next time", "check again before asking")
TRIGGERS = ("qa-fail", "ci-red", "correction")
CLASSES = ("lesson", "check")
ARCHIVED = ("reverted", "retired")
HALF_LIFE_DAYS = 90
PROMOTE_AT = 2


def ledger_dir():
    """Ledger directory: env LEARNING_LEDGER, else learning/ledger next to this script."""
    return os.environ.get("LEARNING_LEDGER") or LEDGER


def misses_path():
    """Misses log: env LEARNING_MISSES, else learning/misses.jsonl next to this script."""
    return os.environ.get("LEARNING_MISSES") or MISSES


def vague(next_time):
    """True when the next step is only a filler ("be careful") or has fewer than MIN_NEXT_WORDS words (so "be careful", "double-check", "pay attention", "check again" all fail)."""
    words = re.sub(r"[^\w\s]", " ", next_time.lower().replace("-", "")).split()
    return len(words) < MIN_NEXT_WORDS or " ".join(words) in FILLERS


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


def load(directory=None):
    directory = directory or ledger_dir()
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


def record(directory, misses, id, role, area, trigger, cls, what, why, next_time, files="", today=None):
    """Write or bump learning/ledger/<id>.md and append one line to the misses log. Returns True for a repeat."""
    today = (today or datetime.date.today()).isoformat()
    path = os.path.join(directory, f"{id}.md")
    repeat = os.path.exists(path)
    if repeat:
        with open(path, encoding="utf-8") as f:
            meta, body = parse(f.read())
        meta["occurrences"] = str(int(meta.get("occurrences", 0)) + 1)
        meta["date"] = today
    else:
        meta = {"id": id, "role": role, "area": area, "files": files, "failure_type": trigger, "trigger": trigger,
                "class": cls, "status": "proposed", "usefulness": "0", "date": today, "occurrences": "1"}
        body = f"What: {what}\nWhy: {why}\nNext time: {next_time}"
    front = "".join(f"{k}: {v}\n" for k, v in meta.items() if v != "")
    os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"---\n{front}---\n{body}\n")
    os.makedirs(os.path.dirname(os.path.abspath(misses)), exist_ok=True)
    with open(misses, "a", encoding="utf-8") as f:
        f.write(json.dumps({"date": today, "id": id, "trigger": trigger, "class": cls, "repeat": repeat}) + "\n")
    return repeat


def repeat_rate(misses, since=None):
    """(repeats, total) over the misses log, from `since` (YYYY-MM-DD) on; (0, 0) when the file is missing or empty."""
    repeats = total = 0
    if os.path.exists(misses):
        with open(misses, encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                row = json.loads(line)
                if since and row["date"] < since:
                    continue
                total += 1
                repeats += bool(row["repeat"])
    return repeats, total


def repeat_rate_line(misses=None, since=None):
    misses = misses or misses_path()
    repeats, total = repeat_rate(misses, since)
    if not total:
        return "Repeat rate: no misses recorded."
    return f"Repeat rate: {100 * repeats / total:.0f}% ({repeats} repeats of {total} recorded misses)"


def promote_text(lesson):
    if lesson.get("class") == "check":
        what = lesson["body"].replace("\n", " ")
        return (f"{lesson['id']}: seen {lesson['occurrences']}x, file a lint/check issue:\n"
                f"  Title: Add a check for {lesson['id']}\n"
                f"  Body: A mechanical slip repeated {lesson['occurrences']}x (role {lesson.get('role')}, area {lesson.get('area')}). "
                f"{what} Add a lint or script check that catches it before review.")
    return f"{lesson['id']}: seen {lesson['occurrences']}x, promote to a playbook rule"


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
    r = sub.add_parser("record")
    r.add_argument("--id", required=True)
    r.add_argument("--role", required=True)
    r.add_argument("--area", required=True)
    r.add_argument("--files", default="")
    r.add_argument("--trigger", required=True, choices=TRIGGERS)
    r.add_argument("--class", dest="cls", required=True, choices=CLASSES)
    r.add_argument("--what", required=True)
    r.add_argument("--why", required=True)
    r.add_argument("--next", dest="next_time", required=True)
    sub.add_parser("promote")
    rr = sub.add_parser("repeat-rate")
    rr.add_argument("--since")
    a = ap.parse_args(argv)
    if a.cmd == "record":
        if not ID_RE.fullmatch(a.id):
            ap.error("--id must match [a-z0-9][a-z0-9-]*")
        if vague(a.next_time):
            ap.error(f"--next is too vague: give a concrete step of at least {MIN_NEXT_WORDS} words, not a filler like 'be careful'")
        again = record(ledger_dir(), misses_path(), a.id, a.role, a.area, a.trigger, a.cls, a.what, a.why, a.next_time, a.files)
        print(f"{a.id}: {'repeat, occurrences bumped' if again else 'recorded'}")
        return 0
    if a.cmd == "repeat-rate":
        print(repeat_rate_line(since=a.since))
        return 0
    lessons = load()
    if a.cmd == "select":
        for l in select(lessons, a.role, a.area, a.budget_words, files=a.files, failure_type=a.failure_type):
            print(f"## {l['id']} ({l.get('status')}, seen {l.get('occurrences', 0)}x)\n{l['body']}\n")
    else:
        for l in to_promote(lessons):
            print(promote_text(l))
    return 0


if __name__ == "__main__":
    sys.exit(main())
