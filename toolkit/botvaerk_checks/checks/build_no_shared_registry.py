"""A PR must not edit a shared registry file (one every parallel PR would touch).

Param `shared_registries`: path globs of files that list every check, row or entry in one place
(default: none; set in `.botvaerk/config.json`). Add a new file per item instead.
Read from the trusted root only, so a PR cannot remove its own file from the list.
"""
from fnmatch import fnmatchcase

from ..api import Result, Status


class NoSharedRegistry:
    id = "build.no-shared-registry"
    stage = "build"
    owner = "developer"
    events = frozenset({"pr", "local"})
    requires = frozenset({"changed_files"})

    def run(self, ctx):
        globs = ctx.config.params(self.id).get("shared_registries", [])
        if not isinstance(globs, list) or not all(isinstance(g, str) for g in globs):
            return Result(self.id, Status.FAIL, ("shared_registries must be a list of path globs",))
        hit = [f for f in ctx.changed_files or [] if any(fnmatchcase(f, g) for g in globs)]
        if not hit:
            return Result(self.id, Status.PASS, evidence=f"0 shared registry files changed ({len(globs)} configured)")
        return Result(self.id, Status.FAIL,
                      tuple(f"{f} is a shared registry; add a new file for your item instead of editing it" for f in hit),
                      f"changed {hit}")


CHECKS = [NoSharedRegistry()]
