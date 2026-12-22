"""Root: the read-only view of a project that part validators use. Filesystem for the CLI, memory for tests."""
import json
import os
import subprocess

from .config import Config, Profile

CHECK_DIR = ".botvaerk/checks"


class Root:
    project_check_dir = CHECK_DIR
    profile = Profile()
    config = Config()
    status_checks_note = "required status checks are not available for this root"

    def read(self, path):
        raise NotImplementedError

    def exists(self, path):
        raise NotImplementedError

    def read_code(self, path):
        """Source text of code that will be executed. The same as read() unless the root splits rules from data."""
        return self.read(path)

    def list_code(self, prefix):
        """Sorted paths of files under `prefix`, as read_code sees them (the trusted side for a split root)."""
        raise NotImplementedError

    def api(self, path):
        """Parsed JSON of a read-only REST GET; raises when it cannot be read."""
        raise RuntimeError("this root has no API access")

    def required_status_checks(self):
        """Names of required status checks, or None when unreadable (see status_checks_note)."""
        return None


class MemoryRoot(Root):
    def __init__(self, files=None, status_checks=None):
        self.files = dict(files or {})
        self._status = status_checks
        self.profile = Profile(self.files.get(".botvaerk/profile.md", ""))
        self.config = Config(json.loads(self.files[".botvaerk/config.json"])) if ".botvaerk/config.json" in self.files else Config()

    def read(self, path):
        return self.files.get(path)

    def exists(self, path):
        return path in self.files or any(p.startswith(path.rstrip("/") + "/") for p in self.files)

    def list_code(self, prefix):
        return sorted(p for p in self.files if p.startswith(prefix))

    def required_status_checks(self):
        return self._status


def _gh(args):
    p = subprocess.run(["gh", "api", *args], capture_output=True, text=True, timeout=60)
    if p.returncode:
        lines = (p.stderr or p.stdout).strip().splitlines()
        raise RuntimeError(lines[-1] if lines else f"gh exited {p.returncode}")
    return json.loads(p.stdout)


class FsRoot(Root):
    def __init__(self, directory, repo=None, gh=_gh):
        self.dir = os.path.realpath(directory)
        self.repo, self._gh = repo, gh
        self.profile = Profile.load(os.path.join(self.dir, ".botvaerk", "profile.md"), root=self.dir)
        self.config = Config.load(os.path.join(self.dir, ".botvaerk", "config.json"), root=self.dir)

    def _path(self, path):
        full = os.path.realpath(os.path.join(self.dir, path))
        return full if full == self.dir or full.startswith(self.dir + os.sep) else None

    def read(self, path):
        full = self._path(path)
        if not full or not os.path.isfile(full):
            return None
        with open(full, encoding="utf-8") as f:
            return f.read()

    def exists(self, path):
        full = self._path(path)
        return bool(full) and os.path.exists(full)

    def list_code(self, prefix):
        base = self._path(prefix)
        if not base or not os.path.isdir(base):
            return []
        return sorted(os.path.relpath(os.path.join(d, f), self.dir).replace(os.sep, "/") for d, _, fs in os.walk(base) for f in fs)

    def api(self, path):
        return self._gh([path])

    def required_status_checks(self):
        if not self.repo:
            self.status_checks_note = "no --repo given, so branch rules were not read"
            return None
        try:
            branch = self._gh([f"repos/{self.repo}"])["default_branch"]
            names = set()
            for rule in self._gh([f"repos/{self.repo}/rules/branches/{branch}"]):
                if rule.get("type") == "required_status_checks":
                    names.update(c["context"] for c in rule.get("parameters", {}).get("required_status_checks", []))
            try:
                prot = self._gh([f"repos/{self.repo}/branches/{branch}/protection/required_status_checks"])
                names.update(prot.get("contexts", []))
                names.update(c["context"] for c in prot.get("checks", []))
            except RuntimeError:
                pass  # no classic protection (404) or not readable: rulesets alone may be the truth
            return sorted(names)
        except (RuntimeError, OSError, subprocess.SubprocessError, ValueError, KeyError) as e:
            self.status_checks_note = f"could not read branch rules of {self.repo} ({e}); the token may lack access"
            return None


class SplitRoot(Root):
    """Trust boundary: rules and code come from `trusted` (the base commit), file facts from `data` (the PR head).
    config and project check code are the trusted root's; every existence/content check reads the data root;
    nothing from the data root is ever executed."""

    def __init__(self, trusted, data):
        self.trusted, self.data = trusted, data
        self.repo = getattr(trusted, "repo", None)
        self.config = trusted.config
        self.profile = data.profile
        self.project_check_dir = trusted.project_check_dir

    def read(self, path):
        return self.data.read(path)

    def exists(self, path):
        return self.data.exists(path)

    def read_code(self, path):
        return self.trusted.read(path)

    def list_code(self, prefix):
        return self.trusted.list_code(prefix)

    def code_exists_in_data(self, path):
        return self.data.exists(path)

    @property
    def status_checks_note(self):
        return self.trusted.status_checks_note

    def api(self, path):
        return self.trusted.api(path)

    def required_status_checks(self):
        return self.trusted.required_status_checks()
