"""The latest '### QA report' says Overall: PASS, has verdict and evidence per AC, and was made by another thread and model than the build.

A change of the low tier (lib.qa_tier) needs no report (SKIP); one that exists is judged as always."""
from ..api import Result, Status
from ..lib import gates, qa_tier


class ValidateQaReport:
    id = "validate.qa-report"
    stage = "validate"
    owner = "qa"
    events = frozenset({"pr"})
    requires = frozenset({"issue", "comments"})

    def run(self, ctx):
        if ctx.pr and ctx.config.low_risk_paths and gates.latest_qa_report(ctx.comments) is None \
                and qa_tier.for_context(ctx) == "low":
            return Result(self.id, Status.SKIP, (qa_tier.LOW_EVIDENCE,), qa_tier.LOW_EVIDENCE)
        if ctx.issue is None:
            if ctx.pr is None:
                return Result(self.id, Status.SKIP, ("no pull request, so no linked issue to check",))
            return Result(self.id, Status.FAIL, ("no linked issue: name it in the branch (claude/<type>-<N>-...) or put 'Closes #N' in the PR body",))
        errs = gates.qa_summary(ctx.issue, ctx.comments, (ctx.pr or {}).get("body"))["errs"]
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs), f"issue #{ctx.issue.get('number')}")


CHECKS = [ValidateQaReport()]
