"""One PR per coherent change, and no two open PRs editing the same file (WARN, never blocks).

Two open PRs that change the same file will conflict when the first merges and must be sequenced or merged into one PR.
Param ignore_globs (default ["changelog.d/*"]): paths that may overlap (each PR has its own fragment).
Needs the GitHub context (the other open PRs' files); it SKIPs without them.
"""
from fnmatch import fnmatchcase

from ..api import Result, Status

DEFAULT_IGNORE = ["changelog.d/*"]


class NoFileOverlap:
    id = "build.no-file-overlap"
    stage = "build"
    owner = "developer"
    events = frozenset({"pr", "local"})
    requires = frozenset({"changed_files", "open_pr_files"})

    def run(self, ctx):
        others = getattr(ctx, "open_pr_files", None) or {}
        if not others:
            return Result(self.id, Status.SKIP, ("no other open PRs known",))
        ignore = ctx.config.params(self.id).get("ignore_globs", DEFAULT_IGNORE)
        mine = {f for f in ctx.changed_files or [] if not any(fnmatchcase(f, g) for g in ignore)}
        hits = []
        for n, files in sorted(others.items(), key=lambda kv: int(kv[0])):
            both = sorted(mine & set(files))
            if both:
                shown = ", ".join(both[:5]) + (f" and {len(both) - 5} more" if len(both) > 5 else "")
                hits.append(f"PR #{n} also changes {shown}; sequence the two or merge them into one PR "
                            "(one PR per coherent change)")
        if hits:
            return Result(self.id, Status.WARN, tuple(hits), f"{len(others)} other open PRs")
        return Result(self.id, Status.PASS, evidence=f"{len(others)} other open PRs, no shared file")


CHECKS = [NoFileOverlap()]
