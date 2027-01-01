#!/usr/bin/env python3
"""Botværk has one version: from 1.0.0 both plugins, toolkit/VERSION and marketplace.json (where it names one) equal the
newest versioned CHANGELOG.md heading ('## Unreleased' is skipped). Below 1.0.0 only the botvaerk plugin has to: plugin
users follow `main`, so the others get their number with a release.

Usage: python3 scripts/check_versions.py [--write] [repo root]
--write sets them all to the CHANGELOG version (scripts/assemble_changelog.py does the same at a release).
Exit 0 = consistent, 1 = mismatch.
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "toolkit"))
from botvaerk_forge import ci  # noqa: E402

PLUGINS = ("plugins/botvaerk/.claude-plugin/plugin.json", "plugins/botvaerk-guard/.claude-plugin/plugin.json")
MARKET = ".claude-plugin/marketplace.json"
TOOLKIT = "toolkit/VERSION"
FIELD = re.compile(r'("version"\s*:\s*")([^"]*)(")')


def newest_version(changelog_text):
    for line in changelog_text.splitlines():
        m = re.match(r"^##\s+v?(\d+\.\d+\.\d+)\s*$", line)
        if m:
            return m.group(1)
    return None


def _read(root, rel):
    try:
        with open(os.path.join(root, rel), encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return None


def versions(root):
    """[(file, version)], one for each place that holds the version; None where a file or its number is missing."""
    out = []
    for rel in PLUGINS:
        found = FIELD.search(_read(root, rel) or "")
        out.append((rel, found and found[2]))
    text = _read(root, TOOLKIT)
    out.append((TOOLKIT, text and text.strip()))
    return out + [(MARKET, m[2]) for m in FIELD.finditer(_read(root, MARKET) or "")]


def write_versions(root, version):
    """Puts `version` in every place that exists."""
    for rel in (*PLUGINS, MARKET, TOOLKIT):
        text = _read(root, rel)
        if text is None:
            continue
        new = version + "\n" if rel == TOOLKIT else FIELD.sub(lambda m: m[1] + version + m[3], text)
        with open(os.path.join(root, rel), "w", encoding="utf-8") as f:
            f.write(new)


def main(argv):
    args = [a for a in argv[1:] if a != "--write"]
    root = args[0] if args else "."
    newest = newest_version(_read(root, "CHANGELOG.md") or "")
    if newest is None:
        ci.error("CHANGELOG.md has no version heading", title="version")
        return 1
    if "--write" in argv:
        write_versions(root, newest)
    checked = versions(root) if int(newest.split(".")[0]) else versions(root)[:1]   # [0] is the botvaerk plugin
    wrong = [(rel, v) for rel, v in checked if v != newest]
    for rel, v in wrong:
        ci.error(f"{rel} says {v} but newest CHANGELOG heading is {newest}; run python3 scripts/check_versions.py --write",
                 title="version")
    if not wrong:
        print(f"ok: version {newest}")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
