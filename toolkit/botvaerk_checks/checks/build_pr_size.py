"""The PR stays small: changed lines below params max_lines (default 400).

Files matching params generated_globs (default none) are ignored when diff_stat lists files;
without diff_stat the PR's additions + deletions are used.
"""
import fnmatch

from ..api import Result, Status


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
        limit, globs = params.get("max_lines", 400), params.get("generated_globs", [])
        files = (ctx.diff_stat or {}).get("files")
        if files:
            total = sum(s.get("additions", 0) + s.get("deletions", 0)
                        for path, s in files.items() if not any(fnmatch.fnmatch(path, g) for g in globs))
        elif "additions" not in ctx.pr and "deletions" not in ctx.pr:
            return Result(self.id, Status.SKIP, ("no additions/deletions or diff_stat available to measure PR size",))
        else:
            total = ctx.pr.get("additions", 0) + ctx.pr.get("deletions", 0)
        if total >= limit:
            return Result(self.id, Status.FAIL, (f"PR changes {total} lines, the limit is below {limit}; split it into smaller PRs",), f"{total} lines")
        return Result(self.id, Status.PASS, evidence=f"{total} lines, limit {limit}")


CHECKS = [PrSize()]
