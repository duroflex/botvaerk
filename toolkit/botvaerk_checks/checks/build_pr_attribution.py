"""The PR description starts with the attribution comment and the requested-by line.

The first two non-empty lines must match the patterns in params {"patterns": [re, re]}.
"""
import re

from ..api import Result, Status

DEFAULT = [r"^<!-- claude-projects-attribution:.*-->$", r"^_Requested by"]


class PrAttribution:
    id = "build.pr-attribution"
    stage = "build"
    owner = "flow"
    events = frozenset({"pr", "local"})
    requires = frozenset({"pr"})

    def run(self, ctx):
        if not ctx.pr:
            return Result(self.id, Status.SKIP, ("no pull request in context",))
        patterns = ctx.config.params(self.id).get("patterns", DEFAULT)
        lines = [l.strip() for l in (ctx.pr.get("body") or "").splitlines() if l.strip()]
        if not patterns:
            return Result(self.id, Status.FAIL, ("params patterns is empty; the check would accept any description",), "no patterns configured")
        errs = []
        for i, pattern in enumerate(patterns):
            line = lines[i] if i < len(lines) else ""
            if not re.search(pattern, line):
                errs.append(f"line {i + 1} of the PR description must match '{pattern}'")
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs), f"{len(lines)} non-empty body lines")


CHECKS = [PrAttribution()]
