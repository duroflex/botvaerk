"""The PR description closes exactly the issue named by the branch.

Branch <prefix><type>-<N>-<topic> (prefix from build.branch-name, default claude/) needs 'Closes #N' (or Fixes/Resolves) in the body and no other
closed issue. Dependabot branches pass; a branch without an issue number is skipped,
unless the body closes an issue (then it fails).
"""
import re

from ..api import Result, Status

CLOSE = re.compile(r"\b(?:close[sd]?|fix(?:es|ed)?|resolve[sd]?):?\s+#(\d+)", re.I)


class PrCloses:
    id = "build.pr-closes"
    stage = "build"
    owner = "developer"
    events = frozenset({"pr", "local"})
    requires = frozenset({"pr"})

    def run(self, ctx):
        if not ctx.pr:
            return Result(self.id, Status.SKIP, ("no pull request in context",))
        ref, body = ctx.pr.get("head_ref", ""), ctx.pr.get("body") or ""
        if ref.startswith("dependabot/"):
            return Result(self.id, Status.PASS, evidence=f"branch {ref}")
        prefix = ctx.config.params("build.branch-name").get("prefix", "claude/")  # same prefix as build.branch-name
        m = re.match(rf"^{re.escape(prefix)}[a-z]+-(\d+)-", ref)
        closed = sorted(set(CLOSE.findall(body)))
        if not m:
            if closed:
                return Result(
                    self.id, Status.FAIL,
                    (f"PR closes #{closed[0]} but the branch names no issue; "
                     f"rename the branch to {prefix}<type>-{closed[0]}-<topic>",),
                    f"branch {ref}, closes {closed}",
                )
            return Result(self.id, Status.SKIP, ("branch names no issue number",), f"branch {ref}")
        n = m.group(1)
        errs = [] if n in closed else [f"branch names issue #{n}, so the PR description must contain 'Closes #{n}'"]
        errs += [f"PR closes #{o} but the branch names #{n}; one PR closes one issue" for o in closed if o != n]
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs), f"branch {ref}, closes {closed}")


CHECKS = [PrCloses()]
