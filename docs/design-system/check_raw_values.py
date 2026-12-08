#!/usr/bin/env python3
"""Fail when source styles use raw colours, font sizes, font families or shadows instead of tokens.

Usage: check_raw_values.py <dir> [--tokens tokens.json]
Scans .css .scss .html .jsx .tsx .vue .svelte files under <dir>.
Skips: the token file given with --tokens, files named *tokens*.json/.css/.scss, node_modules, .git,
and any line containing `raw-ok: <reason>` (for example `/* raw-ok: brand logo svg */`).
Exit 0 = clean, 1 = findings (one ::error:: line each), 2 = usage error.
"""
import os
import re
import sys

EXTS = {".css", ".scss", ".html", ".jsx", ".tsx", ".vue", ".svelte"}
SKIP_DIRS = {"node_modules", ".git", "dist", "build"}
RAW_OK = re.compile(r"raw-ok:\s*\w")
HEX = re.compile(r"#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{4}|[0-9a-fA-F]{3})\b")
COLOR_FN = re.compile(r"\b(?:rgba?|hsla?)\(", re.I)
FONT_SIZE = re.compile(r"font-size\s*:\s*(?!var\()[^;}]*?\d+(?:\.\d+)?(?:px|rem)\b", re.I)
FONT_SIZE_JS = re.compile(r"fontSize\s*:\s*['\"]?\d+(?:\.\d+)?(?:px|rem)?['\"]?", re.I)
FONT_FAMILY = re.compile(r"font-family\s*:\s*(?!\s*var\()[^;}]*[A-Za-z]", re.I)
FONT_FAMILY_JS = re.compile(r"fontFamily\s*:\s*['\"][^'\"]+['\"]")
SHADOW = re.compile(r"(?:box|text)-shadow\s*:\s*(?!\s*(?:var\(|none\b|inherit\b|initial\b|unset\b))[^;}]*\S", re.I)


def is_token_file(path, tokens):
    if tokens and os.path.abspath(path) == tokens:
        return True
    base = os.path.basename(path).lower()
    return "tokens" in base


def scan_line(line):
    found = []
    if HEX.search(line):
        found.append("raw hex colour " + HEX.search(line).group(0))
    m = COLOR_FN.search(line)
    if m:
        found.append("raw colour function " + m.group(0))
    if FONT_SIZE.search(line) or FONT_SIZE_JS.search(line):
        found.append("raw font size")
    if FONT_FAMILY.search(line) or FONT_FAMILY_JS.search(line):
        found.append("raw font family")
    if SHADOW.search(line):
        found.append("raw shadow")
    return found


def scan_file(path):
    out = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for n, line in enumerate(f, 1):
                if RAW_OK.search(line):
                    continue
                for what in scan_line(line):
                    out.append((n, what, line.strip()[:80]))
    except OSError as e:
        out.append((0, f"unreadable ({e})", ""))
    return out


def scan_dir(root, tokens=None):
    tokens = os.path.abspath(tokens) if tokens else None
    results = []
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(files):
            p = os.path.join(dirpath, name)
            if os.path.splitext(name)[1].lower() not in EXTS or is_token_file(p, tokens):
                continue
            for n, what, text in scan_file(p):
                results.append((p, n, what, text))
    return results


def main(argv):
    args = argv[1:]
    tokens = None
    if "--tokens" in args:
        i = args.index("--tokens")
        if i + 1 >= len(args):
            print("usage: check_raw_values.py <dir> [--tokens tokens.json]", file=sys.stderr)
            return 2
        tokens = args[i + 1]
        del args[i:i + 2]
    if len(args) != 1 or not os.path.isdir(args[0]):
        print("usage: check_raw_values.py <dir> [--tokens tokens.json]", file=sys.stderr)
        return 2
    results = scan_dir(args[0], tokens)
    for p, n, what, text in results:
        print(f"::error file={p},line={n},title=raw value::{what}: {text}")
    if not results:
        print(f"ok: no raw values in {args[0]}")
    return 1 if results else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
