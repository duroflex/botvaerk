"""Every check run on the PR head has completed green (success, neutral or skipped).

Param ignore (default []): check run names left out entirely (e.g. this check's own job).
A run that is not completed and is not ignored is reported as "still running" (FAIL).
"""
from ..api import Result, Status

GREEN = {"success", "neutral", "skipped"}


class CiGreen:
    id = "build.ci-green"
    stage = "build"
    owner = "developer"
    events = frozenset({"pr", "local"})
    requires = frozenset({"check_runs"})

    def run(self, ctx):
        ignore = set(ctx.config.params(self.id).get("ignore") or [])
        runs = [r for r in ctx.check_runs or [] if r.get("name") not in ignore]
        if not runs:
            return Result(self.id, Status.SKIP, ("no check runs to evaluate for this commit",))
        pending = [r.get("name", "?") for r in runs if r.get("status") != "completed"]
        bad = [r.get("name", "?") for r in runs if r.get("status") == "completed" and r.get("conclusion") not in GREEN]
        if bad or pending:
            findings = [f"check run '{n}' is still running; wait for it" for n in pending]
            findings += [f"check run '{n}' is not green; fix or re-run it" for n in bad]
            return Result(self.id, Status.FAIL, tuple(findings), f"{len(runs)} check runs")
        return Result(self.id, Status.PASS, evidence=f"{len(runs)} check runs")


CHECKS = [CiGreen()]
