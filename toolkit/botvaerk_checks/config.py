"""Project configuration (.botvaerk/config.json) and profile (.botvaerk/profile.md)."""
import fnmatch
import os
import re

from . import strict_json

# protected_branches, branch_prefix, allowed_types belong to the git-guard plugin: accepted and stored, no behaviour here.
KEYS = {"owner", "params", "waivers", "protected_branches", "branch_prefix", "allowed_types"}


class ConfigError(ValueError):
    pass


def _contain(path, root):
    """Refuse a path (symlinks followed) that resolves outside root."""
    if root is None:
        return
    real, base = os.path.realpath(path), os.path.realpath(root)
    if real != base and not real.startswith(base + os.sep):
        raise ConfigError(f"'{path}' resolves outside the project root ({real}); remove the symlink or put the file inside the project")


class Config:
    def __init__(self, data=None):
        data = data or {}
        unknown = sorted(set(data) - KEYS)
        if unknown:
            raise ConfigError(f"unknown config key(s): {', '.join(unknown)}; allowed: {', '.join(sorted(KEYS))}")
        self.owner = data.get("owner", "")
        self._params = data.get("params", {})
        self._waivers = data.get("waivers", {})
        self.git_guard = {k: data[k] for k in ("protected_branches", "branch_prefix", "allowed_types") if k in data}

    @classmethod
    def load(cls, path=".botvaerk/config.json", root=None):
        _contain(path, root)
        if not os.path.isfile(path):
            return cls()
        with open(path, encoding="utf-8") as f:
            try:
                return cls(strict_json.loads(f.read()))
            except ValueError as e:
                raise ConfigError(f"{path}: {e}") from e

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
    def load(cls, path=".botvaerk/profile.md", root=None):
        _contain(path, root)
        if not os.path.isfile(path):
            return cls()
        with open(path, encoding="utf-8") as f:
            return cls(f.read())

    def section(self, title):
        return self._sections.get(title)

    def bullets(self, title):
        body = self.section(title) or ""
        return [m.group(1).strip() for m in re.finditer(r"^\s*[-*]\s+(.*\S)\s*$", body, re.M)]
