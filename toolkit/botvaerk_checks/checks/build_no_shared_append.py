"""Shared append-only files are not edited by feature PRs (they collide in parallel PRs).

Params: shared_files (default ["CHANGELOG.md"]), allow_label (default "changelog-edit").
"""
import fnmatch

from ..api import Result, Status


def label_names(ctx):
    raw = list(ctx.labels or []) + list((ctx.pr or {}).get("labels") or [])
    return {x.get("name") if isinstance(x, dict) else x for x in raw}


class NoSharedAppend:
    id = "build.no-shared-append"
    stage = "build"
    events = frozenset({"pr", "local"})
    requires = frozenset({"changed_files"})

    def run(self, ctx):
        p = ctx.config.params(self.id)
        shared = p.get("shared_files") or ["CHANGELOG.md"]
        label = p.get("allow_label") or "changelog-edit"
        hit = [f for f in ctx.changed_files if any(fnmatch.fnmatchcase(f, s) for s in shared)]
        if not hit or label in label_names(ctx):
            return Result(self.id, Status.PASS, evidence=f"{len(hit)} shared files changed")
        return Result(self.id, Status.FAIL, tuple(f"{f} is shared and append-only; use a changelog.d fragment, or add label '{label}'" for f in hit), f"changed {hit}")


CHECKS = [NoSharedAppend()]
