"""plugin.json version equals the newest versioned CHANGELOG.md heading ('## Unreleased' is skipped).

Params (build.versions): plugin_json (default plugins/botvaerk/.claude-plugin/plugin.json),
changelog (default CHANGELOG.md). Skipped when the plugin file does not exist in this repo.
"""
import json
import re

from ..api import Result, Status

HEADING = re.compile(r"^##\s+v?(\d+\.\d+\.\d+)\s*$")


def newest_version(text):
    for line in text.splitlines():
        m = HEADING.match(line)
        if m:
            return m.group(1)
    return None


class Versions:
    id = "build.versions"
    stage = "build"
    owner = "developer"
    events = frozenset({"pr", "local", "release"})
    requires = frozenset({"repo_files"})

    def run(self, ctx):
        p = ctx.config.params(self.id)
        plugin = p.get("plugin_json", "plugins/botvaerk/.claude-plugin/plugin.json")
        changelog = p.get("changelog", "CHANGELOG.md")
        text = ctx.read(plugin)
        if text is None:
            return Result(self.id, Status.SKIP, (f"{plugin} does not exist in this repo, so there is no version to compare",))
        try:
            version = json.loads(text).get("version")
        except (ValueError, AttributeError):
            return Result(self.id, Status.FAIL, (f"{plugin} is not a JSON object; fix it",), plugin)
        log = ctx.read(changelog)
        if log is None:
            return Result(self.id, Status.FAIL, (f"{changelog} is missing; add it with a versioned heading",), plugin)
        newest = newest_version(log)
        ev = f"{plugin} {version}, {changelog} {newest}"
        if version != newest:
            return Result(self.id, Status.FAIL, (f"plugin.json says {version} but newest CHANGELOG heading is {newest}; make them equal",), ev)
        return Result(self.id, Status.PASS, evidence=ev)


CHECKS = [Versions()]
