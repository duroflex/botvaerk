"""A PR that changes protected paths (CI, config, toolkit) should not mix in unrelated files.

Such PRs go straight to main and the owner reviews them, so unrelated files are easy to miss. This is a
WARN (shown in the summary, never blocks): a workflow change often comes with its script.
Param `protected_paths`: path globs (default: the paths the merge bot refuses).
"""
from fnmatch import fnmatchcase

from ..api import Result, Status

DEFAULT = [".github/workflows/*", ".github/actions/*", ".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS",
           ".botvaerk/*", "toolkit/*"]  # same set the merge bot refuses


class ProtectedPathPure:
    id = "build.protected-path-pure"
    owner = "developer"
    stage = "build"
    events = frozenset({"pr", "local"})
    requires = frozenset({"changed_files"})

    def run(self, ctx):
        globs = ctx.config.params(self.id).get("protected_paths") or DEFAULT
        if not isinstance(globs, list) or not all(isinstance(g, str) for g in globs):
            return Result(self.id, Status.FAIL, ("protected_paths must be a list of path globs",))
        files = list(ctx.changed_files or [])
        prot = [f for f in files if any(fnmatchcase(f, g) for g in globs)]
        other = [f for f in files if f not in prot]
        evidence = f"{len(prot)} protected, {len(other)} other files"
        if prot and other:
            shown = ", ".join(other[:10]) + (f" and {len(other) - 10} more" if len(other) > 10 else "")
            return Result(self.id, Status.WARN,
                          (f"this PR changes protected paths and also unrelated files ({shown}); "
                           f"consider splitting it so the owner reviews only CI/config changes",), evidence)
        return Result(self.id, Status.PASS, evidence=evidence)


CHECKS = [ProtectedPathPure()]
