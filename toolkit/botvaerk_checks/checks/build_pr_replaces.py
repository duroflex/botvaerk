"""The PR description says what it removes or replaces (see factory/references/clean-code.md).

A line containing 'Removes' or 'Replaces' must have text after it on the same line, or, when it is a
heading, non-empty lines below it up to the next heading. 'Nothing, because ...' is an answer.
Dependabot branches pass.
"""
import re

from ..api import Result, Status

KEY = re.compile(r"\b(removes?|replaces?)\b", re.I)
HEADING = re.compile(r"^\s*#{1,6}\s")
FILLER = re.compile(r"^[\s:*_/&,.\-]*(?:(?:and|or|removes?|replaces?)\b[\s:*_/&,.\-]*)*", re.I)


def replaces_ok(body):
    lines = body.splitlines()
    for i, line in enumerate(lines):
        m = KEY.search(line)
        if not m:
            continue
        if not HEADING.match(line) and FILLER.sub("", line[m.start():]).strip():
            return True
        for l in lines[i + 1:]:
            if HEADING.match(l):
                break
            if l.strip() and not l.strip().startswith(("```", "~~~")):
                return True
    return False


class PrReplaces:
    id = "build.pr-replaces"
    stage = "build"
    owner = "developer"
    events = frozenset({"pr", "local"})
    requires = frozenset({"pr"})

    def run(self, ctx):
        if not ctx.pr:
            return Result(self.id, Status.SKIP, ("no pull request in context",))
        ref = ctx.pr.get("head_ref", "")
        if ref.startswith("dependabot/") or replaces_ok(ctx.pr.get("body") or ""):
            return Result(self.id, Status.PASS, evidence=f"branch {ref}")
        return Result(self.id, Status.FAIL, ("PR description needs a 'Removes / replaces' line saying what this change removes or replaces (or 'Nothing, because ...')",), f"branch {ref}")


CHECKS = [PrReplaces()]
