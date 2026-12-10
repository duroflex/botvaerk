"""No failed or unfinished check run on the head commit (latest run per workflow and name).

Param ignore (default []): check run names dropped entirely before evaluation (e.g. a job of this very run).
The exact own stage-gates and toolkit checks are always ignored. No check runs at all passes (parity with stage_gates.py; the gate must never skip).
"""
from ..api import Result, Status
from ..lib import gates


class CiGreen:
    id = "build.ci-green"
    stage = "build"
    owner = "developer"
    events = frozenset({"pr", "local"})
    requires = frozenset({"check_runs", "workflow_runs"})

    def run(self, ctx):
        all_runs = list(ctx.check_runs or [])
        ignore = set(ctx.config.params(self.id).get("ignore") or [])
        runs = [r for r in all_runs if r.get("name") not in ignore]
        errs = gates.check_ci(runs, ctx.workflow_runs)
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs), f"{len(runs)} check runs")


CHECKS = [CiGreen()]
