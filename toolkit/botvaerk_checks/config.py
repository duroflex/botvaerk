"""Project configuration (.botvaerk/config.json) and profile (.botvaerk/profile.md)."""
import fnmatch
import os
import re

from botvaerk_forge import FORGES

from . import strict_json
from .lib import low_risk, protected

# allowed_types/branch_prefix/protected_branches belong to the git guard hook; the engine ignores them.
DOES_NOT_FIT = "does_not_fit"
KEYS = {"owner", "forge", "params", "waivers", DOES_NOT_FIT, "allowed_types", "branch_prefix", "protected_branches",
        protected.KEY, low_risk.KEY}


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
        if data is None:
            data = {}
        data = self._obj(data, "config")
        self.unknown_keys = sorted(set(data) - KEYS)  # ignored; the runner notes them
        self.owner = data.get("owner", "")
        self.forge = data.get("forge")   # the code host; None: BOTVAERK_FORGE, else GitHub (botvaerk_forge.forge_name)
        if "forge" in data and self.forge not in list(FORGES):
            raise ConfigError(f"forge must be one of: {', '.join(sorted(FORGES))}; got {self.forge!r}")
        self._params = self._obj(data.get("params"), "params")
        self._waivers = self._obj(data.get("waivers"), "waivers")
        self._does_not_fit = self._reasons(data.get(DOES_NOT_FIT, {}))
        try:
            self.protected_paths = protected.parse(data.get(protected.KEY, []))
            self.low_risk_paths = low_risk.parse(data.get(low_risk.KEY, []))
        except ValueError as e:
            raise ConfigError(str(e)) from None

    @staticmethod
    def _obj(value, what):
        if value is None:
            return {}
        if not isinstance(value, dict):
            raise ConfigError(f"{what} must be a JSON object, got {type(value).__name__}")
        return value

    @staticmethod
    def _reasons(value):
        if not isinstance(value, dict):
            raise ConfigError(f'{DOES_NOT_FIT} must be a JSON object such as {{"<check id>": "<reason>"}}, got {type(value).__name__}')
        bad = sorted(k for k, v in value.items() if not (isinstance(v, str) and v.strip()))
        if bad:
            raise ConfigError(f"{DOES_NOT_FIT}: write a reason in words for {', '.join(bad)}; it cannot be empty")
        return value

    @classmethod
    def load(cls, path=".botvaerk/config.json", root=None):
        _contain(path, root)
        if not os.path.isfile(path):
            return cls()
        with open(path, encoding="utf-8") as f:
            try:
                return cls(strict_json.loads(f.read()))
            except ValueError as e:
                if isinstance(e, ConfigError):
                    raise
                raise ConfigError(f"{path}: {e}") from e

    def params(self, check_id):
        return dict(self._params.get(check_id, {}))

    def does_not_fit(self, check_id):
        """The reason the project gives for this exact check id (no globs), or None."""
        return self._does_not_fit.get(check_id)

    def skip_on_draft(self, check_id):
        """params.<check id>.skip_on_draft as written; False when absent."""
        value = self._params.get(check_id)
        return value.get("skip_on_draft", False) if isinstance(value, dict) else False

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
