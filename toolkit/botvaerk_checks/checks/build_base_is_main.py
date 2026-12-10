"""The PR targets the default branch.

Stacked PRs (base is another branch) are not allowed: wait for the parent PR to merge, then branch
from fresh main and retarget. Dependabot is not exempt. Param default_branch (default "main").
"""
from ..api import Result, Status


class BaseIsMain:
    id = "build.base-is-main"
    stage = "build"
    events = frozenset({"pr", "local"})
    requires = frozenset({"pr"})

    def run(self, ctx):
        if not ctx.pr:
            return Result(self.id, Status.SKIP, ("no pull request in context",))
        main = ctx.config.params(self.id).get("default_branch", "main")
        base = ctx.pr.get("base_ref", "")
        evidence = f"base {base}, default {main}"
        if base != main:
            return Result(
                self.id, Status.FAIL,
                (f"base is '{base}', not '{main}': do not stack PRs; wait for the parent PR to merge, "
                 f"then branch from fresh {main} and retarget",),
                evidence,
            )
        return Result(self.id, Status.PASS, evidence=evidence)


CHECKS = [BaseIsMain()]
