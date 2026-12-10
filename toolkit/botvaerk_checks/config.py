"""Project configuration (.botvaerk/config.json) and profile (.botvaerk/profile.md)."""
import fnmatch
import json
import os
import re

# allowed_types/branch_prefix/protected_branches belong to the git guard hook and release_sources to the release gate; the engine ignores them.
KEYS = {"owner", "params", "waivers", "allowed_types", "branch_prefix", "protected_branches", "release_sources"}


class ConfigError(ValueError):
    pass


class Config:
    def __init__(self, data=None):
        data = data or {}
        unknown = sorted(set(data) - KEYS)
        if unknown:
            raise ConfigError(f"unknown config key(s): {', '.join(unknown)}; allowed: {', '.join(sorted(KEYS))}")
        self.owner = data.get("owner", "")
        self._params = data.get("params", {})
        self._waivers = data.get("waivers", {})

    @classmethod
    def load(cls, path=".botvaerk/config.json"):
        if not os.path.isfile(path):
            return cls()
        with open(path, encoding="utf-8") as f:
            return cls(json.load(f))

    def params(self, check_id):
        return dict(self._params.get(check_id, {}))

    def waiver(self, check_id):
        for pattern, reason in self._waivers.items():
            if fnmatch.fnmatchcase(check_id, pattern):
                return reason
        return None


class Profile:
    HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")

    def __init__(self, text=""):
        """Each heading owns the text up to the next heading of the same or higher level."""
        lines = text.splitlines()
        heads = [(i, len(m.group(1)), m.group(2)) for i, l in enumerate(lines) if (m := self.HEADING.match(l))]
        self._sections = {}
        for k, (i, level, title) in enumerate(heads):
            end = next((j for j, lv, _ in heads[k + 1:] if lv <= level), len(lines))
            self._sections.setdefault(title, "\n".join(lines[i + 1:end]).strip())

    @classmethod
    def load(cls, path=".botvaerk/profile.md"):
        if not os.path.isfile(path):
            return cls()
        with open(path, encoding="utf-8") as f:
            return cls(f.read())

    def section(self, title):
        return self._sections.get(title)

    def bullets(self, title):
        body = self.section(title) or ""
        return [m.group(1).strip() for m in re.finditer(r"^\s*[-*]\s+(.*\S)\s*$", body, re.M)]
