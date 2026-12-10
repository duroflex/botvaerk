"""The issue named by the branch has a Test plan with a level (unit, integration, e2e) per acceptance criterion."""
from ..api import Result, Status
from ..lib import gates


class ReadyTestPlan:
    id = "ready.test-plan"
    stage = "ready"
    events = frozenset({"pr"})
    requires = frozenset({"issue", "comments"})

    def run(self, ctx):
        if ctx.issue is None:
            return Result(self.id, Status.SKIP, ("no issue named by the branch, so no test plan to check",))
        errs = gates.check_test_plan(ctx.issue, ctx.comments)
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs), f"issue #{ctx.issue.get('number')}")


CHECKS = [ReadyTestPlan()]
