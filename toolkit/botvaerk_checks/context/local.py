"""LocalContext: a Context backed by git and the working tree (for the pre-push hook)."""
import functools
import os
import contextlib
import shutil
import subprocess
import tempfile

from ..areas import read_claim
from ..config import Config, Profile
from ..lib.codeowners import LOCATIONS
from .trust import TrustDefaults


class LocalContext(TrustDefaults):
    def __init__(self, base="origin/main", body_file=None, cwd="."):
        self.cwd = cwd
        self.base = base
        self._body = ""
        if body_file:
            with open(body_file, encoding="utf-8") as f:
                self._body = f.read()
        self.issue = None
        self.comments = []
        self.labels = []
        self.check_runs = []
        self.workflow_runs = []
        self.label_events = []
        self.open_pr_files = {}  # needs GitHub
        self.pr_file_changes = []  # needs GitHub

    @functools.cached_property
    def area_claim(self):
        return read_claim(self.cwd)

    @functools.cached_property
    def commits(self):
        """[{sha, author_date}] of `git log BASE..HEAD` (commits not on base); [] when there are none."""
        out = self._git("log", "--format=%H%x09%aI", f"{self.base}..HEAD")
        return [{"sha": s, "author_date": d} for s, d in (l.split("\t", 1) for l in out.splitlines() if "\t" in l)]

    def refresh_runs(self):
        pass  # nothing to fetch

    def compare_files(self, base, head):
        return None  # needs GitHub

    def reachable_from(self, repo, base, sha):
        return None  # needs GitHub

    def _git(self, *args):
        p = subprocess.run(["git", *args], cwd=self.cwd, capture_output=True, encoding="utf-8", errors="replace")
        if p.returncode != 0:
            raise ValueError(f"git {' '.join(args)} failed: {p.stderr.strip()}")
        return p.stdout

    @functools.cached_property
    def _merge_base(self):
        return self._git("merge-base", self.base, "HEAD").strip()

    @functools.cached_property
    def _numstat(self):
        out = self._git("diff", "--numstat", "-z", "--no-renames", self._merge_base, "HEAD")  # -z: names unquoted
        rows = [r.split("\t", 2) for r in out.split("\0") if r]
        return [(0 if a == "-" else int(a), 0 if d == "-" else int(d), p) for a, d, p in rows]

    @property
    def head_sha(self):
        return self._git("rev-parse", "HEAD").strip()

    @functools.cached_property
    def pr(self):
        user = subprocess.run(["git", "config", "user.name"], cwd=self.cwd, capture_output=True, text=True).stdout.strip()
        return {
            "head_ref": self._git("rev-parse", "--abbrev-ref", "HEAD").strip(),
            "base_ref": self.base,
            "title": self._git("log", "-1", "--format=%s").strip(),
            "body": self._body, "user": user,
            "additions": self.diff_stat["additions"], "deletions": self.diff_stat["deletions"],
            "labels": [],
        }

    @functools.cached_property
    def changed_files(self):
        return [p for _, _, p in self._numstat]

    @functools.cached_property
    def tree(self):
        return sorted(p for p in self._git("ls-files", "-z", "--full-name", ":/").split("\0") if p)

    @functools.cached_property
    def diff_stat(self):
        return {"additions": sum(a for a, _, _ in self._numstat),
                "deletions": sum(d for _, d, _ in self._numstat), "files": len(self._numstat),
                "per_file": {p: {"additions": a, "deletions": d} for a, d, p in self._numstat}}

    def read(self, path):
        try:
            with open(os.path.join(self.cwd, path), encoding="utf-8") as f:
                return f.read()
        except (OSError, UnicodeDecodeError):
            return None

    @functools.cached_property
    def config(self):
        return Config.load(os.path.join(self.cwd, ".botvaerk/config.json"))

    @functools.cached_property
    def profile(self):
        return Profile.load(os.path.join(self.cwd, ".botvaerk/profile.md"))


@contextlib.contextmanager
def trusted_root_from_merge_base(base="origin/main", cwd="."):
    """Yield a temp dir holding `.botvaerk/`, `.github/workflows/` and the CODEOWNERS files as of `git merge-base BASE HEAD`; removed on exit.

    If the merge-base has none of them, the dir is empty (built-in defaults apply).
    """
    def git(*args, raw=False):
        p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=not raw)
        if p.returncode != 0:
            err = p.stderr if not raw else p.stderr.decode(errors="replace")
            raise ValueError(f"git {' '.join(args)} failed: {err.strip()}")
        return p.stdout
    mb = git("merge-base", base, "HEAD").strip()
    root = tempfile.mkdtemp(prefix="botvaerk-trusted-")
    try:
        paths = [d for d in (".botvaerk", ".github/workflows", *LOCATIONS) if git("ls-tree", "-r", "--name-only", mb, "--", d).strip()]
        if paths:  # workflows too: any.rules-alive checks the base commit's wiring
            tar = git("archive", "--format=tar", mb, *paths, raw=True)
            p = subprocess.run(["tar", "-x", "-C", root], input=tar, capture_output=True)
            if p.returncode != 0:
                raise ValueError(f"tar failed: {p.stderr.decode(errors='replace').strip()}")
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)
