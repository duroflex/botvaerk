"""No failed or unfinished check run on the head commit (latest run per workflow and name; only the exact own stage-gates and toolkit checks are ignored)."""
from ..api import Result, Status
from ..lib import gates


class CiGreen:
    id = "build.ci-green"
    stage = "build"
    events = frozenset({"pr"})
    requires = frozenset({"check_runs", "workflow_runs"})

    def run(self, ctx):
        errs = gates.check_ci(ctx.check_runs, ctx.workflow_runs)
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs), f"{len(ctx.check_runs)} check runs")


CHECKS = [CiGreen()]
