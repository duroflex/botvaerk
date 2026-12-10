"""The issue named by the branch has a Test plan with a level (unit, integration, e2e) per acceptance criterion."""
from ..api import Result, Status
from ..lib import gates


class ReadyTestPlan:
    id = "ready.test-plan"
    stage = "ready"
    owner = "qa"
    events = frozenset({"pr"})
    requires = frozenset({"issue", "comments"})

    def run(self, ctx):
        if ctx.issue is None:
            if ctx.pr is None:
                return Result(self.id, Status.SKIP, ("no pull request, so no linked issue to check",))
            return Result(self.id, Status.FAIL, ("no linked issue: name it in the branch (claude/<type>-<N>-...) or put 'Closes #N' in the PR body",))
        errs = gates.check_test_plan(ctx.issue, ctx.comments)
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs), f"issue #{ctx.issue.get('number')}")


CHECKS = [ReadyTestPlan()]
