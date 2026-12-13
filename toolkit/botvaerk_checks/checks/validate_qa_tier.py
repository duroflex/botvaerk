"""The QA depth the diff needs (trivial, light or deep, by script) and whether the QA report's model fits it.

Params: risky_globs (replaces the risky path globs), deep_lines (default 400). A QA report with 'QA by:' on a deep
diff must come from an Opus-family model (FAIL otherwise); an Opus QA on a light diff is a WARN (waste).
"""
from ..api import Result, Status
from ..lib import gates, qa_tier


class ValidateQaTier:
    id = "validate.qa-tier"
    stage = "validate"
    owner = "qa"
    events = frozenset({"pr"})
    requires = frozenset({"pr", "comments", "changed_files"})

    def run(self, ctx):
        if not ctx.pr:
            return Result(self.id, Status.SKIP, ("no pull request in context",))
        lines = (ctx.pr.get("additions") or 0) + (ctx.pr.get("deletions") or 0) if ctx.pr.get("additions") is not None else None
        t = qa_tier.tier(ctx.changed_files, lines, ctx.config.params(self.id))
        evidence = qa_tier.EVIDENCE.format(t)
        rep = gates.latest_qa_report(ctx.comments)
        qa = gates.QA_BY.search((rep or {}).get("body") or "")
        if qa:
            opus = "opus" in qa.group(2).lower()
            if t == "deep" and not opus:
                return Result(self.id, Status.FAIL, (f"deep diff: QA model '{qa.group(2)}' is not Opus-family; have an Opus thread redo the QA",), evidence)
            if t == "light" and opus:
                return Result(self.id, Status.WARN, (f"light diff: QA on Opus is more than needed; Haiku or Sonnet is enough",), evidence)
        return Result(self.id, Status.PASS, (), evidence)


CHECKS = [ValidateQaTier()]
