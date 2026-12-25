"""No failed or unfinished check run on the head commit (latest run per workflow and name).

Param ignore (default []): check run names dropped entirely before evaluation (e.g. a job of this very run).
The exact own stage-gates and toolkit checks are always ignored. No check runs at all passes (the gate must never skip).
A workflow run still unfinished counts as unfinished unless one of its check runs is (that one is judged or ignored). A
newest workflow run that ended cancelled, startup_failure or stale without any check run FAILs.
Param wait_minutes (default 0 = judge once): while the only findings are unfinished check runs, fetch the head commit's runs
again every 30 seconds until none is unfinished or the time is up. A failed run, the time running out or a failed refetch FAILs.
A workflow seen unfinished while waiting that then ends unsuccessfully without any check run FAILs too.
"""
import sys
import time

from ..api import Result, Status
from ..lib import gates
from ..lib.params import ParamError, number

POLL_SECONDS = 30


class CiGreen:
    id = "build.ci-green"
    stage = "build"
    owner = "developer"
    events = frozenset({"pr", "local"})
    requires = frozenset({"check_runs", "workflow_runs"})

    def __init__(self, clock=time.monotonic, sleep=time.sleep):
        self.clock, self.sleep = clock, sleep  # tests inject a fake clock

    def run(self, ctx):
        params = ctx.config.params(self.id)
        try:
            minutes = number(self.id, params, "wait_minutes", 0)
        except ParamError as e:
            return Result(self.id, Status.FAIL, (str(e),))
        if minutes < 0:
            return Result(self.id, Status.FAIL, (f"config error: param 'wait_minutes' of {self.id} must be 0 or more, got {minutes!r}",))
        ignore = set(params.get("ignore") or [])
        runs, found = self._judge(ctx, ignore)
        evidence = f"{len(runs)} check runs"
        if not (minutes and found and all(pending for pending, _ in found)):
            return self._result([m for _, m in found], evidence)

        start = self.clock()
        deadline = start + minutes * 60
        print(f"{self.id}: waiting up to {minutes:g} min for unfinished check runs", file=sys.stderr)
        waited = set()
        while found and all(pending for pending, _ in found):
            left = deadline - self.clock()
            if left <= 0:
                msg = f"still waiting on unfinished check runs after wait_minutes={minutes:g}; re-run the check when they are done"
                return self._result([msg] + [m for _, m in found], evidence)
            try:
                waited |= gates.unfinished_workflows(ctx.workflow_runs)
                self.sleep(min(POLL_SECONDS, left))
                ctx.refresh_runs()
                runs, found = self._judge(ctx, ignore, waited)
            except Exception as e:  # never pass on runs that could not be read again
                return self._result([f"could not fetch the check runs again while waiting: {type(e).__name__}: {e}"], evidence)
            evidence = f"{len(runs)} check runs, waited {(self.clock() - start) / 60:.1f} min"
        return self._result([m for _, m in found], evidence)

    def _judge(self, ctx, ignore, waited=()):
        """(check runs counted, findings). Workflow runs are read first: one that reads as finished then has all its check runs."""
        workflow_runs = list(ctx.workflow_runs or [])
        all_runs = list(ctx.check_runs or [])
        runs = [r for r in all_runs if r.get("name") not in ignore]
        # An unfinished ignored job explains why its workflow run is unfinished; without it that run would show up as
        # pending under the workflow's name: a gate would fail on itself, and two gates that ignore each other would
        # wait for each other.
        scoped = [r for r in all_runs if r.get("name") not in ignore or r.get("status") in gates.PENDING]
        found = gates.ci_findings(scoped, workflow_runs, ignore=ignore)
        found += [(False, m) for m in gates.ended_without_check_runs(all_runs, workflow_runs, waited, ignore)]
        return runs, found

    def _result(self, errs, evidence):
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs), evidence)


CHECKS = [CiGreen()]
