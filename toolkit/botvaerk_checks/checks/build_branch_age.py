"""A PR branch does not live long: age from its first commit not on base (author date) to now.

Params: branches (a glob or a list of globs on the head branch, default `claude/*`; other branches, such as release and sync
PRs, are never aged: SKIP); warn_days (default 1) WARNs above it; block_days (default 3) FAILs above it. Land the
work, or split the finished part into its own PR and close the rest. In the local context
(pre-push hook, no repo known) it only WARNs, unless `block_local: true` is set. No commits not on base: SKIP.
"""
from datetime import datetime, timezone
from fnmatch import fnmatchcase

from ..api import Result, Status
from ..lib.params import ParamError, flag, number, str_list


def _parse(text):
    try:
        d = datetime.fromisoformat((text or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


class BranchAge:
    id = "build.branch-age"
    stage = "build"
    owner = "developer"
    events = frozenset({"pr", "local"})
    requires = frozenset({"pr", "commits"})

    def __init__(self, now=None):
        self.now = now or (lambda: datetime.now(timezone.utc))  # tests inject a fixed clock

    def run(self, ctx):
        params = ctx.config.params(self.id)
        try:
            globs = params.get("branches")
            globs = [globs] if isinstance(globs, str) and globs else str_list(self.id, params, "branches", ["claude/*"])
            warn, block = number(self.id, params, "warn_days", 1), number(self.id, params, "block_days", 3)
            block_local = flag(self.id, params, "block_local")
        except ParamError as e:
            return Result(self.id, Status.FAIL, (str(e),))
        head = (ctx.pr or {}).get("head_ref") or ""
        if not any(fnmatchcase(head, g) for g in globs):
            return Result(self.id, Status.SKIP, (f"branch '{head}' does not match branches {', '.join(globs)}; not aged",))
        dates = [d for d in (_parse(c.get("author_date")) for c in ctx.commits or []) if d]
        if not dates:
            return Result(self.id, Status.SKIP, ("no commit with an author date on the branch; cannot measure its age",))
        age = (self.now() - min(dates)).total_seconds() / 86400
        evidence = f"{age:.1f} days since the first commit, warn above {warn}, block above {block}"
        fix = "land it, or split the finished part into its own PR and close the rest"
        if age > block and (ctx.repo or block_local):
            return Result(self.id, Status.FAIL, (f"branch is {age:.1f} days old (limit {block}); {fix}",), evidence)
        if age > warn:
            return Result(self.id, Status.WARN, (f"branch is {age:.1f} days old (warn above {warn}); {fix}",), evidence)
        return Result(self.id, Status.PASS, evidence=evidence)


CHECKS = [BranchAge()]
