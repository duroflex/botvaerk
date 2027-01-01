#!/usr/bin/env python3
"""Check that plugins/botvaerk/.claude-plugin/plugin.json version matches the newest versioned
CHANGELOG.md heading ('## Unreleased' is skipped).

Usage: python3 scripts/check_versions.py [plugin_json] [changelog]
Exit 0 = consistent, 1 = mismatch.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "toolkit"))
from botvaerk_forge import ci  # noqa: E402


def newest_version(changelog_text):
    for line in changelog_text.splitlines():
        m = re.match(r"^##\s+v?(\d+\.\d+\.\d+)\s*$", line)
        if m:
            return m.group(1)
    return None


def main(argv):
    plugin = argv[1] if len(argv) > 1 else "plugins/botvaerk/.claude-plugin/plugin.json"
    changelog = argv[2] if len(argv) > 2 else "CHANGELOG.md"
    with open(plugin, encoding="utf-8") as f:
        version = json.load(f).get("version")
    with open(changelog, encoding="utf-8") as f:
        newest = newest_version(f.read())
    if version != newest:
        ci.error(f"plugin.json says {version} but newest CHANGELOG heading is {newest}", title="version")
        return 1
    print(f"ok: version {version}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
