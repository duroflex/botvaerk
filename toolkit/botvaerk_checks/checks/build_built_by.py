"""A PR that is ready for review says who built it: 'Built by: <thread> | <model>' in the PR, the linked issue or a Build plan comment.

QA independence cannot be judged without it. Draft PRs are skipped.
"""
from ..api import Result, Status
from ..lib import gates


class BuiltBy:
    id = "build.built-by"
    stage = "build"
    owner = "flow"
    events = frozenset({"pr", "local"})
    requires = frozenset({"pr", "issue", "comments"})

    def run(self, ctx):
        if not ctx.pr:
            return Result(self.id, Status.SKIP, ("no pull request in context",))
        if ctx.pr.get("draft"):
            return Result(self.id, Status.SKIP, ("PR is a draft",))
        found = gates.BUILT_BY.search(gates.strip_fences(ctx.pr.get("body"))) or gates.parse_built_by(ctx.issue, ctx.comments or [])
        if found:
            return Result(self.id, Status.PASS, (), "Built by line found")
        return Result(self.id, Status.FAIL, ("add 'Built by: <thread> | <model>' to the PR description, the issue or a Build plan comment",))


CHECKS = [BuiltBy()]
