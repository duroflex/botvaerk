"""ALIAS of build.base-allowed, kept for one minor version (remove after the next minor).

The PR targets the default branch (param default_branch, default "main"); stacked PRs fail. New projects
use build.base-allowed, which also supports integration branches through `allowed_bases`.
"""
from .build_base_allowed import evaluate


class BaseIsMain:
    id = "build.base-is-main"
    stage = "build"
    events = frozenset({"pr", "local"})
    requires = frozenset({"pr"})

    def run(self, ctx):
        main = ctx.config.params(self.id).get("default_branch", "main")
        return evaluate(self.id, ctx, {}, main)


CHECKS = [BaseIsMain()]
