"""The PR description says what it removes or replaces (see factory/references/clean-code.md).

A line that starts with the label 'Removes', 'Replaces', 'Removed' or 'Replaced' (or 'Removes / replaces'; optional
heading or bold; with a colon, as a heading, or in bold) must be answered: text after its colon or, for a
heading, bold or empty label, the non-empty lines below it up to the next heading. Code fences and HTML comments are
ignored. 'Nothing' needs a reason ('Nothing, because ...'); TODO, n/a and <placeholder> text do not count.
Dependabot branches pass.
"""
import re

from ..api import Result, Status
from ..lib.sections import real_lines, section_after, strip_noise

WORD = r"(?:removes?|removed|replaces?|replaced)"
LABEL = re.compile(rf"^\s{{0,3}}(?P<head>#{{1,6}}\s*)?(?:[-*]\s+)?(?P<b1>\*\*|__)?\s*{WORD}(?:\s*/\s*{WORD})?(?![A-Za-z0-9])"
                   r"(?P<sep>[\s*_]*:?[\s*_]*)(?P<rest>.*)$", re.I)
NOT_AN_ANSWER = re.compile(r"^\W*(?:todo|tbd|n\.?/?\.?a|none|-+)\W*(?:$|\b)", re.I)
NOTHING = re.compile(r"^\W*(?:nothing|nope|no|nil|intet|ingen)\b", re.I)


def answered(text):
    text = text.strip()
    if not re.search(r"\w", re.sub(r"<[^<>]*>", "", text)) or text.startswith("<") or NOT_AN_ANSWER.match(text):
        return False
    if NOTHING.match(text):
        return bool(re.search(r"\bbecause\s+\w", text, re.I))
    return True


def replaces_ok(body):
    lines = strip_noise(body).splitlines()
    for i, line in enumerate(lines):
        m = LABEL.match(line)
        if not m:
            continue
        heading = bool(m.group("head"))
        tail = m.group("sep") + m.group("rest")
        if not (heading or m.group("b1") or ":" in m.group("sep")):
            continue  # a sentence that merely starts with the word
        # Words after the label ('Removes or replaces', 'Removes (optional)') are part of the label; only text
        # after a colon answers on the same line, otherwise the non-empty section below must.
        answer = tail.split(":", 1)[1].strip("*_ \t") if ":" in tail else ""
        parts = [answer] if answer else real_lines(section_after(lines, i))
        if answered(" ".join(parts)):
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
        return Result(self.id, Status.FAIL, ("PR description needs a 'Removes / replaces:' line saying what this change removes or replaces (or 'Nothing, because ...')",), f"branch {ref}")


CHECKS = [PrReplaces()]
