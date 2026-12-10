"""Every check run on the PR head has completed green (success, neutral or skipped)."""
from ..api import Result, Status

GREEN = {"success", "neutral", "skipped"}


class CiGreen:
    id = "build.ci-green"
    stage = "build"
    events = frozenset({"pr", "local"})
    requires = frozenset({"check_runs"})

    def run(self, ctx):
        runs = ctx.check_runs or []
        if not runs:
            return Result(self.id, Status.SKIP, ("no check runs reported for this commit",))
        bad = [r.get("name", "?") for r in runs if r.get("status") != "completed" or r.get("conclusion") not in GREEN]
        if bad:
            return Result(self.id, Status.FAIL, tuple(f"check run '{n}' is not green; fix or re-run it" for n in bad), f"{len(runs)} check runs")
        return Result(self.id, Status.PASS, evidence=f"{len(runs)} check runs")


CHECKS = [CiGreen()]
