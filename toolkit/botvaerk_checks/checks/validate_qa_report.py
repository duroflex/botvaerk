"""The latest '### QA report' says Overall: PASS, has verdict and evidence per AC, and was made by another thread and model than the build."""
from ..api import Result, Status
from ..lib import gates


class ValidateQaReport:
    id = "validate.qa-report"
    stage = "validate"
    events = frozenset({"pr"})
    requires = frozenset({"issue", "comments"})

    def run(self, ctx):
        if ctx.issue is None:
            return Result(self.id, Status.SKIP, ("no issue named by the branch, so no QA report to check",))
        errs = gates.qa_summary(ctx.issue, ctx.comments)["errs"]
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs), f"issue #{ctx.issue.get('number')}")


CHECKS = [ValidateQaReport()]
