"""The linked issue carries a plan comment with a 'Built by:' line, posted before the PR was opened.

If the PR has no created_at, only the presence of the plan is checked.
"""
import re

from ..api import Result, Status

BUILT_BY = re.compile(r"^\s*Built by:\s*\S", re.I | re.M)


class Plan:
    id = "build.plan"
    stage = "build"
    events = frozenset({"pr", "local"})
    requires = frozenset({"pr", "comments"})

    def run(self, ctx):
        if not ctx.pr:
            return Result(self.id, Status.SKIP, ("no pull request in context",))
        plans = [c for c in ctx.comments if BUILT_BY.search(c.get("body") or "")]
        if not plans:
            return Result(self.id, Status.FAIL, ("post a plan comment with a 'Built by:' line on the linked issue before building",), f"{len(ctx.comments)} comments")
        opened = ctx.pr.get("created_at")
        if opened:
            early = [c for c in plans if (c.get("created_at") or "") and c["created_at"] <= opened]
            if not early:
                return Result(self.id, Status.FAIL, ("the plan comment must be posted before the PR is opened; post it first next time and note the delay in the PR",), f"PR opened {opened}")
        return Result(self.id, Status.PASS, evidence=plans[0].get("url") or "plan comment")


CHECKS = [Plan()]
