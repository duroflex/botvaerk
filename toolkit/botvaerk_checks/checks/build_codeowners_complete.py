"""Every file the PR adds or changes is owned by a rule in CODEOWNERS.

Looks for `.github/CODEOWNERS`, `CODEOWNERS`, `docs/CODEOWNERS` (GitHub's order, first found wins) and applies
last-match-wins. A file whose last matching rule has no owner counts as unowned. Deleted files and the old
names of renames are ignored. No CODEOWNERS at all fails. Runs on the `pr` event only, never in the local git guard (a project
with partial CODEOWNERS would fail every push); CI opts in with `--only build.codeowners-complete`.
"""
from ..api import Result, Status
from ..lib import codeowners as co


class CodeownersComplete:
    id = "build.codeowners-complete"
    stage = "build"
    owner = "developer"
    events = frozenset({"pr"})
    requires = frozenset({"changed_files"})

    def run(self, ctx):
        path, text = co.locate(ctx.read)
        if path is None:
            return Result(self.id, Status.FAIL, (f"no CODEOWNERS file found (looked in {', '.join(co.LOCATIONS)}); add one that owns every path",))
        paths = co.touched_paths(getattr(ctx, "pr_file_changes", None), ctx.changed_files)
        if not paths:
            return Result(self.id, Status.SKIP, ("the PR changes no files",))
        missing = co.unowned(co.parse(text), paths)
        if missing:
            shown = ", ".join(missing[:20]) + (f" and {len(missing) - 20} more" if len(missing) > 20 else "")
            return Result(self.id, Status.FAIL, (f"{len(missing)} changed file(s) have no owner in {path}: {shown}; add a rule that owns them",), f"{path}, {len(paths)} files")
        return Result(self.id, Status.PASS, evidence=f"{path}, {len(paths)} files all owned")


CHECKS = [CodeownersComplete()]
