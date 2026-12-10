"""A release needs the owner's yes: a comment by the owner that authorises it.

Approval words come from param approve_words (default yes, approved, go, ok, godkendt).
"""
import re

from ..api import Result, Status

DEFAULT_WORDS = ["yes", "approved", "go", "ok", "godkendt"]
NEGATIONS = {"not", "no", "hold", "wait", "but", "don't", "dont", "ikke", "stop", "nej", "vent"}
REVOKE = {"hold", "wait", "no", "stop", "nej", "vent"}


def _tokens(text):
    return [t.lower() for t in re.findall(r"[\w'’]+", text)]


def is_approval(body, words):
    """First line starts with an approve word, then only end or punctuation, and holds no negation."""
    lines = (body or "").strip().splitlines()
    if not lines:
        return False
    line = lines[0].strip().lstrip("*_\"'(").strip()
    alts = "|".join(re.escape(w) for w in sorted({w.lower() for w in words}, key=len, reverse=True))
    if not alts:
        return False
    m = re.match(rf"(?:{alts})(?![\w'’])[*_\"')]*\s*(.*)$", line, re.I)
    if not m:
        return False
    rest = m.group(1)
    if rest and not re.match(r"[.,!:;\-–—]", rest):
        return False
    return not (set(t.replace("’", "'") for t in _tokens(line)) & NEGATIONS)


def revokes(body):
    return bool(set(_tokens(body or "")) & REVOKE)


def approved(comments, owner, words):
    """Index of the first owner comment that approves and is not revoked by a later owner comment."""
    mine = [(i, c) for i, c in enumerate(comments) if (c.get("user") or "").lower() == owner.lower()]
    for n, (i, c) in enumerate(mine):
        if is_approval(c.get("body"), words) and not any(revokes(d.get("body")) for _, d in mine[n + 1:]):
            return c
    return None


class DeliverOwnerYes:
    id = "deliver.owner-yes"
    stage = "deliver"
    owner = "qa"
    events = frozenset({"release"})
    requires = frozenset({"comments"})

    def run(self, ctx):
        owner = ctx.config.owner
        if not owner:
            return Result(self.id, Status.SKIP, ("no owner in .botvaerk/config.json",))
        words = {w.lower() for w in ctx.config.params(self.id).get("approve_words", DEFAULT_WORDS)}
        c = approved(ctx.comments, owner, words)
        if c is not None:
            return Result(self.id, Status.PASS, evidence=c.get("url") or f"comment by {owner}")
        return Result(self.id, Status.FAIL, (f"no approving comment by the owner {owner}; ask for a yes ({', '.join(sorted(words))}) before the release",), f"{len(ctx.comments)} comment(s)")


CHECKS = [DeliverOwnerYes()]
