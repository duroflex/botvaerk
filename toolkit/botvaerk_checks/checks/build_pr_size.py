"""The PR stays small: changed lines below params max_lines (default 400) and at most params max_files files (default 15).

Excluded from both counts: files matching params generated_globs (default none) and files marked
`linguist-generated` in `.gitattributes` (read from the trusted root, so a PR cannot mark its own files).
Exclusion needs the per-file stats of diff_stat (`per_file`); without them the PR's additions + deletions and
changed-file count are used as they are.

Only the root `.gitattributes` of the trusted root is read. Without a full base checkout there, `linguist-generated`
marks do not apply and those files count: the local run (pre-push hook) has no `.gitattributes` in its trusted root,
and neither does a sparse base checkout that leaves it out. Use generated_globs (from config.json) to exclude them there too.
"""
import fnmatch

from ..api import Result, Status
from ..lib import codeowners as co


def generated_by_attributes(text):
    """Return a predicate: is `path` marked linguist-generated (last matching line wins, `-` or `=false` unsets)."""
    lines = []
    for raw in (text or "").splitlines():
        parts = raw.split("#", 1)[0].split()
        state = None
        for attr in parts[1:]:
            if attr in ("linguist-generated", "linguist-generated=true", "linguist-generated=1"):
                state = True
            elif attr in ("-linguist-generated", "!linguist-generated", "linguist-generated=false", "linguist-generated=0"):
                state = False
        if parts and state is not None:
            lines.append((parts[0], state))
    def marked(path):
        for pattern, state in reversed(lines):
            if co.matches(pattern, path):
                return state
        return False
    return marked


class PrSize:
    id = "build.pr-size"
    stage = "build"
    owner = "developer"
    events = frozenset({"pr", "local"})
    requires = frozenset({"pr"})

    def run(self, ctx):
        if not ctx.pr:
            return Result(self.id, Status.SKIP, ("no pull request in context",))
        params = ctx.config.params(self.id)
        max_lines, max_files, globs = params.get("max_lines", 400), params.get("max_files", 15), params.get("generated_globs", [])
        stat = ctx.diff_stat or {}
        per_file = stat.get("per_file") or (stat["files"] if isinstance(stat.get("files"), dict) else None)
        skipped = 0
        if per_file:
            read = getattr(ctx, "trusted_read", ctx.read)
            attr = generated_by_attributes(read(".gitattributes"))
            kept = {p: s for p, s in per_file.items() if not (any(fnmatch.fnmatch(p, g) for g in globs) or attr(p))}
            skipped = len(per_file) - len(kept)
            lines = sum(s.get("additions", 0) + s.get("deletions", 0) for s in kept.values())
            files = len(kept)
        elif "additions" not in ctx.pr and "deletions" not in ctx.pr:
            return Result(self.id, Status.SKIP, ("no additions/deletions or diff_stat available to measure PR size",))
        else:
            lines = ctx.pr.get("additions", 0) + ctx.pr.get("deletions", 0)
            files = stat["files"] if isinstance(stat.get("files"), int) else len(ctx.changed_files or [])
        problems = []
        if lines >= max_lines:
            problems.append(f"PR changes {lines} lines, the limit is below {max_lines}; split it into smaller PRs")
        if files > max_files:
            problems.append(f"PR changes {files} files, the limit is {max_files}; split it into smaller PRs")
        evidence = f"{lines} lines, limit {max_lines}; {files} files, limit {max_files}" + (f"; {skipped} generated excluded" if skipped else "")
        if problems:
            return Result(self.id, Status.FAIL, tuple(problems), evidence)
        return Result(self.id, Status.PASS, evidence=evidence)


CHECKS = [PrSize()]
