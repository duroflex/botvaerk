"""Shared append-only files are not edited by feature PRs (they collide in parallel PRs).

Params: shared_files (default ["CHANGELOG.md"]), allow_label (default "changelog-edit").
The label only bypasses when the owner set it: the last ctx.label_events entry for the label
must be {action "labeled", actor == ctx.config.owner}.
"""
import fnmatch

from ..api import Result, Status


def label_names(ctx):
    raw = list(ctx.labels or []) + list((ctx.pr or {}).get("labels") or [])
    return {x.get("name") if isinstance(x, dict) else x for x in raw}


def owner_set(ctx, label):
    owner = ctx.config.owner
    last = None
    for ev in ctx.label_events or []:
        if ev.get("label") == label:
            last = ev
    if not owner or last is None or last.get("action", "labeled") != "labeled":
        return False
    a = last.get("actor")
    return isinstance(a, str) and a.casefold() == owner.casefold()


class NoSharedAppend:
    id = "build.no-shared-append"
    stage = "build"
    owner = "developer"
    events = frozenset({"pr", "local"})
    requires = frozenset({"changed_files"})

    def run(self, ctx):
        p = ctx.config.params(self.id)
        shared = p.get("shared_files") or ["CHANGELOG.md"]
        label = p.get("allow_label") or "changelog-edit"
        hit = [f for f in ctx.changed_files if any(fnmatch.fnmatchcase(f, s) for s in shared)]
        if not hit or (label in label_names(ctx) and owner_set(ctx, label)):
            return Result(self.id, Status.PASS, evidence=f"{len(hit)} shared files changed")
        return Result(self.id, Status.FAIL, tuple(f"{f} is shared and append-only; use a changelog.d fragment, or ask the owner to add label '{label}'" for f in hit), f"changed {hit}")


CHECKS = [NoSharedAppend()]
