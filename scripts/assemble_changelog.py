#!/usr/bin/env python3
"""Assemble changelog fragments into a new CHANGELOG.md version section (release step).

Usage: python3 scripts/assemble_changelog.py <version> [fragments_dir] [changelog]
Reads every changelog.d/*.md except README.md in filename order, writes '## <version>' above the
newest existing version heading of CHANGELOG.md, then deletes the fragments.
Both plugins, toolkit/VERSION and marketplace.json next to the changelog get the same number.
Exit 0 = done, 1 = bad input (no fragments, bad or duplicate version).
"""
import os
import re
import sys

import check_versions

VERSION = re.compile(r"^\d+\.\d+\.\d+$")


def fragment_files(directory):
    return sorted(n for n in os.listdir(directory) if n.endswith(".md") and n != "README.md")


def bullets(text):
    text = text.strip()
    return text if text.startswith("- ") else "- " + text


def assemble(changelog_text, version, fragments):
    section = f"## {version}\n" + "\n".join(bullets(f) for f in fragments) + "\n\n"
    lines = changelog_text.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if line.startswith("## "):
            return "".join(lines[:i]) + section + "".join(lines[i:])
    return changelog_text.rstrip("\n") + "\n\n" + section.rstrip("\n") + "\n"


def main(argv):
    if len(argv) < 2 or not VERSION.match(argv[1]):
        print("usage: assemble_changelog.py <major.minor.patch> [fragments_dir] [changelog]")
        return 1
    version = argv[1]
    directory = argv[2] if len(argv) > 2 else "changelog.d"
    changelog = argv[3] if len(argv) > 3 else "CHANGELOG.md"
    names = fragment_files(directory)
    if not names:
        print("no fragments to assemble")
        return 1
    with open(changelog, encoding="utf-8") as f:
        text = f.read()
    if re.search(rf"^##\s+v?{re.escape(version)}\s*$", text, re.M):
        print(f"version {version} already in {changelog}")
        return 1
    contents = []
    for n in names:
        with open(os.path.join(directory, n), encoding="utf-8") as f:
            body = f.read().strip()
        if not body:
            print(f"empty fragment {n}")
            return 1
        contents.append(body)
    with open(changelog, "w", encoding="utf-8") as f:
        f.write(assemble(text, version, contents))
    check_versions.write_versions(os.path.dirname(os.path.abspath(changelog)), version)
    for n in names:
        os.remove(os.path.join(directory, n))
    print(f"assembled {len(names)} fragments into {version}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
