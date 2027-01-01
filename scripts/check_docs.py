#!/usr/bin/env python3
"""The docs say nothing that goes stale or is not true.

Fails on:
  - a hand-written number of checks or tests in README or docs (docs/proof.md is written by a script);
  - `ADR nnnn` with no file docs/adr/nnnn-*.md;
  - a retired flow (release candidates, batches, the "next" bot) in README or the quick start;
  - a README that does not say what Botværk is, where it works, its licence, who may contribute and that issues
    may get no answer.
Numbers in code (fenced or inline) are real output and are not judged.
Usage: python3 scripts/check_docs.py [repo root]
"""
import os
import re
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
GENERATED = "docs/proof.md"
DOCS = ("README.md", "docs", "toolkit/README.md", "toolkit/docs")
ADR_AREAS = DOCS + (".github", "plugins", "learning", "scripts", "toolkit", "examples")
COUNT = re.compile(r"\b\d[\d,]*\s+(?:(?:engine|deterministic|read-only|unit|script)\s+)?(?:checks|tests)\b", re.I)
ADR = re.compile(r"\bADR[ -]?(\d{4})\b")
RETIRED = re.compile(r"release candidate|\brc\b|\bbatch(?:es)?\b|\bnext[ -](?:bot|flow|branch)\b|`next`|reusable-next-bot", re.I)
REQUIRED = ("software factory", "GitHub is the only plug-in", "Apache 2.0", "by invitation only", "no promise of an answer")


def files(root, areas, suffixes):
    """Repo paths under `areas` with one of `suffixes`; tests and their made-up data are left out."""
    found = set()
    for area in areas:
        top = os.path.join(root, area)
        if os.path.isfile(top):
            found.add(area)
        for folder, dirs, names in os.walk(top):
            dirs[:] = [d for d in dirs if d not in ("tests", "__pycache__")]
            found.update(os.path.relpath(os.path.join(folder, n), root).replace(os.sep, "/")
                         for n in names if n.endswith(suffixes) and not n.startswith("test_"))
    return sorted(found)


def prose(text):
    """The text without code, line numbers kept."""
    text = re.sub(r"(?ms)^ *(```|~~~).*?^ *\1 *$", lambda m: "\n" * m.group(0).count("\n"), text)
    return re.sub(r"`[^`\n]*`", "", text)


def hits(pattern, text):
    return [(text.count("\n", 0, m.start()) + 1, m) for m in pattern.finditer(text)]


def problems(root):
    def read(path):
        with open(os.path.join(root, path), encoding="utf-8") as f:
            return f.read()

    out = []
    for path in files(root, DOCS, (".md",)):
        if path != GENERATED:
            out += [f"{path}:{n}: '{m.group(0)}' is a hand-written count; leave the number out (docs/proof.md has figures)"
                    for n, m in hits(COUNT, prose(read(path)))]
    adr_dir = os.path.join(root, "docs", "adr")
    known = {n[:4] for n in os.listdir(adr_dir)} if os.path.isdir(adr_dir) else set()
    for path in files(root, ADR_AREAS, (".md", ".py", ".yml", ".yaml")):
        out += [f"{path}:{n}: there is no docs/adr/{m.group(1)}-*.md" for n, m in hits(ADR, read(path)) if m.group(1) not in known]
    for path in ("README.md", "docs/quick-start.md"):
        out += [f"{path}:{n}: '{m.group(0)}' names a retired flow" for n, m in hits(RETIRED, read(path))]
    readme = " ".join(read("README.md").split())
    out += [f"README.md does not say '{s}'" for s in REQUIRED if s.lower() not in readme.lower()]
    return out


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    found = problems(args[0] if args else ROOT)
    for line in found:
        print(line)
    if not found:
        print("docs ok")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
