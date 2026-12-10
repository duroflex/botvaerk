"""A release needs the owner's yes: a comment by the owner that authorises it.

Approval words come from param approve_words (default yes, approved, go, ok, godkendt).
"""
from ..api import Result, Status

DEFAULT_WORDS = ["yes", "approved", "go", "ok", "godkendt"]


class DeliverOwnerYes:
    id = "deliver.owner-yes"
    stage = "deliver"
    events = frozenset({"release"})
    requires = frozenset({"comments"})

    def run(self, ctx):
        owner = ctx.config.owner
        if not owner:
            return Result(self.id, Status.SKIP, ("no owner in .botvaerk/config.json",))
        words = {w.lower() for w in ctx.config.params(self.id).get("approve_words", DEFAULT_WORDS)}
        for c in ctx.comments:
            tokens = [t.strip(".,!:;()*_\"'").lower() for t in (c.get("body") or "").split()]
            if (c.get("user") or "").lower() == owner.lower() and tokens and tokens[0] in words:
                return Result(self.id, Status.PASS, evidence=c.get("url") or f"comment by {owner}")
        return Result(self.id, Status.FAIL, (f"no approving comment by the owner {owner}; ask for a yes ({', '.join(sorted(words))}) before the release",), f"{len(ctx.comments)} comment(s)")


CHECKS = [DeliverOwnerYes()]
