"""The PR title is '<type>: ...' and the type matches the branch claude/<type>-....

Allowed types come from params {"allowed_types": [...]}. Dependabot PRs pass (author dependabot[bot] and branch dependabot/...).
"""
import re

from ..api import Result, Status

TYPES = ["feat", "fix", "chore", "docs", "eval", "sec"]
BRANCH = re.compile(r"^claude/([a-z]+)-")


class PrTitle:
    id = "build.pr-title"
    stage = "build"
    owner = "developer"
    events = frozenset({"pr", "local"})
    requires = frozenset({"pr"})

    def run(self, ctx):
        if not ctx.pr:
            return Result(self.id, Status.SKIP, ("no pull request in context",))
        ref, title = ctx.pr.get("head_ref", ""), ctx.pr.get("title") or ""
        if (ctx.pr.get("user") or "").endswith("[bot]") and ctx.pr["user"].startswith("dependabot") and ref.startswith("dependabot/"):
            return Result(self.id, Status.PASS, evidence=f"branch {ref}")
        allowed = ctx.config.params(self.id).get("allowed_types", TYPES)
        m = re.match(r"^([a-z]+): \S", title)
        if not m or m.group(1) not in allowed:
            return Result(self.id, Status.FAIL, (f"title must be '<type>: <summary>' with type one of {', '.join(allowed)}",), f"title {title!r}")
        b = BRANCH.match(ref)
        if b and b.group(1) != m.group(1):
            return Result(self.id, Status.FAIL, (f"title type '{m.group(1)}' must equal the branch type '{b.group(1)}'",), f"title {title!r}, branch {ref}")
        return Result(self.id, Status.PASS, evidence=f"title {title!r}, branch {ref}")


CHECKS = [PrTitle()]
