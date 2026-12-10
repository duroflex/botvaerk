"""A change to dependencies, charts or lockfiles links an ADR in the PR body or the plan comment.

Params: dependency_globs (list of path globs, matched on the full path and on the file name).
"""
import fnmatch
import re

from ..api import Result, Status

DEFAULT_GLOBS = [
    "requirements*.txt", "package.json", "package-lock.json", "pnpm-lock.yaml", "poetry.lock",
    "go.mod", "go.sum", "Cargo.toml", "Cargo.lock", "Chart.yaml", "Chart.lock", "Pipfile.lock", "Gemfile.lock",
    "pyproject.toml", "uv.lock", "yarn.lock", "Dockerfile*",
]
ADR = re.compile(r"(?:^|[\s(\[<:/])(?:[\w.\-/:@%]*/)?docs/adr/\d{4}-[\w.\-]+\.md\b", re.I)
BUILT_BY = re.compile(r"^\s*Built by:", re.I | re.M)


class AdrRequired:
    id = "build.adr-required"
    stage = "build"
    owner = "architect"
    events = frozenset({"pr", "local"})
    requires = frozenset({"pr", "changed_files"})

    def run(self, ctx):
        globs = ctx.config.params(self.id).get("dependency_globs", DEFAULT_GLOBS)
        hit = sorted(f for f in ctx.changed_files if any(fnmatch.fnmatch(f, g) or fnmatch.fnmatch(f.rsplit("/", 1)[-1], g) for g in globs))
        if not hit:
            return Result(self.id, Status.SKIP, ("no dependency, chart or lockfile changed",))
        texts = [(ctx.pr or {}).get("body") or ""] + [c.get("body") or "" for c in ctx.comments if BUILT_BY.search(c.get("body") or "")]
        if any(ADR.search(t) for t in texts):
            return Result(self.id, Status.PASS, evidence=f"changed: {', '.join(hit)}")
        return Result(self.id, Status.FAIL, ("link the ADR (a path or URL to docs/adr/NNNN-title.md) in the PR description or the plan comment; the owner decides dependency changes",), f"changed: {', '.join(hit)}")


CHECKS = [AdrRequired()]
