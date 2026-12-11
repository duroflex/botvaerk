"""The PR description has a verification section with real output.

A line containing 'verified', 'verification' or 'evidence' must be followed, up to the next heading,
by at least one non-empty line that is not a code fence marker. Dependabot branches pass.
"""
import re

from ..api import Result, Status
from ..lib.sections import real_lines, section_after

HEADING = re.compile(r"^\s*(?:#{1,6}\s*)?\**[^\n]*\b(verified|verification|evidence)\b[^\n]*$", re.I)


def evidence_ok(body):
    lines = body.splitlines()
    return any(real_lines(section_after(lines, i)) for i, line in enumerate(lines) if HEADING.match(line))


class PrEvidence:
    id = "build.pr-evidence"
    stage = "build"
    owner = "developer"
    events = frozenset({"pr", "local"})
    requires = frozenset({"pr"})

    def run(self, ctx):
        if not ctx.pr:
            return Result(self.id, Status.SKIP, ("no pull request in context",))
        ref = ctx.pr.get("head_ref", "")
        if ref.startswith("dependabot/"):
            return Result(self.id, Status.PASS, evidence=f"branch {ref}")
        if evidence_ok(ctx.pr.get("body") or ""):
            return Result(self.id, Status.PASS, evidence=f"branch {ref}")
        return Result(self.id, Status.FAIL, ("PR description needs a 'How it was verified' section with real run output (pasted test or command output)",), f"branch {ref}")


CHECKS = [PrEvidence()]
