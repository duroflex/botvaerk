#!/usr/bin/env python3
"""Fail when an old name comes back: no tracked file may hold a name listed in `toolkit/renames.json`, neither in its
path nor in its text. The history (changelog, decision records) and the files the table allows are left out. Standard
library only. Exit 0 = clean, 1 = findings."""
import json
import os
import re
import subprocess
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
TABLE = os.path.join("toolkit", "renames.json")


def load(root=ROOT):
    with open(os.path.join(root, TABLE), encoding="utf-8") as f:
        return json.load(f)


def pattern(entry):
    """The entry's own `pattern`, else `old` as a whole word: no letter, digit or `_` may continue it."""
    if "pattern" in entry:
        return re.compile(entry["pattern"])
    old = entry["old"]
    head = r"(?<![A-Za-z0-9_])" if old[0].isalnum() else ""
    tail = r"(?![A-Za-z0-9_])" if old[-1].isalnum() else ""
    return re.compile(head + re.escape(old) + tail)


def skipped(path, table):
    return any(path == a or a.endswith("/") and path.startswith(a) for a in table["allowed"]) or any(path == h or h.endswith("/") and path.startswith(h) for h in table["history"])


def findings(files, table):
    """`files`: {path: text}. One line per old name per line of a file."""
    rules = [(e, pattern(e)) for e in table["renames"]]
    out = []
    for path, text in sorted(files.items()):
        if skipped(path, table):
            continue
        kept = table.get("allowed_text", {}).get(path, [])
        for number, line in [(0, path), *enumerate(text.splitlines(), 1)]:
            for words in kept:
                line = line.replace(words, "")
            for entry, rule in rules:
                if rule.search(line):
                    say = f"write `{entry['new']}`" if entry["new"] else "it was removed"
                    out.append(f"{path}:{number}: old name `{entry['old']}`, {say}")
    return out


def tracked(root=ROOT):
    names = subprocess.run(["git", "ls-files", "-z"], cwd=root, check=True, capture_output=True, text=True).stdout.split("\0")
    out = {}
    for name in filter(None, names):
        try:
            with open(os.path.join(root, name), encoding="utf-8") as f:
                out[name] = f.read()
        except (UnicodeDecodeError, FileNotFoundError, IsADirectoryError):
            out[name] = ""   # a binary or deleted file: its path is still judged
    return out


def main():
    found = findings(tracked(), load())
    for line in found:
        print(line)
    print(f"old names: {len(found)} findings" if found else "old names ok")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
