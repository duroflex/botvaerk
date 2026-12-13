"""The PR description (and comments by bots) has no bare GitHub @mention: it would notify a real account.

Wrap names in backticks (`@name`). Code spans, fenced blocks (an unclosed one runs to the end), 4-space-indented lines, HTML comments, emails and attribution lines are ignored.
"""
import re

from ..api import Result, Status
from ..lib.gates import strip_fences

INDENTED = re.compile(r"^(?: {4}|\t).*$", re.M)
CODE = re.compile(r"`[^`\n]*`")
MENTION = re.compile(r"(?<![\w`@/.])@([A-Za-z0-9][A-Za-z0-9-]*(?:/[\w.-]+)?)")
ATTRIBUTION = re.compile(r"^\s*(?:_?Requested by|Co-Authored-By:|Claude-Session:|Built by:|QA by:)", re.I)


def bare_mentions(text):
    text = re.sub(r"<!--.*?-->", "", text or "", flags=re.S)
    text = CODE.sub("", INDENTED.sub("", strip_fences(text)))
    return sorted({m for line in text.splitlines() if not ATTRIBUTION.match(line) for m in MENTION.findall(line)})


class NoBareMentions:
    id = "build.no-bare-mentions"
    stage = "build"
    owner = "flow"
    events = frozenset({"pr", "local"})
    requires = frozenset({"pr", "comments"})

    def run(self, ctx):
        if not ctx.pr:
            return Result(self.id, Status.SKIP, ("no pull request in context",))
        texts = [("PR description", ctx.pr.get("body"))] + [
            (f"comment by {c.get('user')}", c.get("body")) for c in ctx.comments or [] if str(c.get("user") or "").endswith("[bot]")]
        errs = [f"{where} mentions @{m}; wrap it in backticks (`@{m}`) so it does not notify anyone"
                for where, t in texts for m in bare_mentions(t)]
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs), f"{len(texts)} texts")


CHECKS = [NoBareMentions()]
