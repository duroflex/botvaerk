"""ALIAS of build.base-allowed, kept for one minor version (remove after the next minor).

The PR targets the default branch (param default_branch, default "main"); stacked PRs fail. New projects
use build.base-allowed (this alias follows its `allowed_bases` and params), which also supports integration branches through `allowed_bases`.
"""
from .build_base_allowed import run_as


class BaseIsMain:
    id = "build.base-is-main"
    stage = "build"
    owner = "developer"
    events = frozenset({"pr", "local"})
    requires = frozenset({"pr"})

    def run(self, ctx):
        return run_as(self.id, ctx)


CHECKS = [BaseIsMain()]
