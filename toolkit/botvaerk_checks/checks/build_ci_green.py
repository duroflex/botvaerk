"""No failed or unfinished check run on the head commit (latest run per name; the toolkit and stage-gate runs are ignored)."""
from ..api import Result, Status
from ..lib import gates


class CiGreen:
    id = "build.ci-green"
    stage = "build"
    events = frozenset({"pr"})
    requires = frozenset({"check_runs"})

    def run(self, ctx):
        errs = gates.check_ci(ctx.check_runs)
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs), f"{len(ctx.check_runs)} check runs")


CHECKS = [CiGreen()]
