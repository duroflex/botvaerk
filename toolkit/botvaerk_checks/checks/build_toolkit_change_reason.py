"""A PR that changes toolkit/ says why in a line 'Why the toolkit must change: <reason>'."""
import re

from ..api import Result, Status

WHY = re.compile(r"^\s*Why the toolkit must change:[ \t]*(\S.*)$", re.I | re.M)


class ToolkitChangeReason:
    id = "build.toolkit-change-reason"
    stage = "build"
    owner = "architect"
    events = frozenset({"pr", "local"})
    requires = frozenset({"pr", "changed_files"})

    def run(self, ctx):
        touched = sorted(f for f in ctx.changed_files if f.startswith("toolkit/"))
        if not touched:
            return Result(self.id, Status.SKIP, ("no file under toolkit/ changed",))
        if WHY.search((ctx.pr or {}).get("body") or ""):
            return Result(self.id, Status.PASS, evidence=f"{len(touched)} toolkit files")
        return Result(self.id, Status.FAIL, ("add a line 'Why the toolkit must change: <reason>' to the PR description",), f"{len(touched)} toolkit files")


CHECKS = [ToolkitChangeReason()]
