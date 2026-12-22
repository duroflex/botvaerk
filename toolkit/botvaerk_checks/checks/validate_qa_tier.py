"""The QA depth the diff needs (trivial, light or deep, by script) and whether the QA report's model fits it.

Params: risky_globs (replaces the risky path globs), deep_lines (default 400). A QA report with 'QA by:' on a deep
diff must come from an Opus-family model (FAIL otherwise); an Opus QA on a light diff is a WARN (waste).
Exception: when the 'Built by:' model is Opus-family, a deep diff takes a Sonnet-family QA (independence wins, validate.qa-report
forbids QA on the build model); Haiku and Opus QA still FAIL there.
With several 'Built by:' lines (a mixed-model build, avoid it) the QA family must not be any builder family and must be the strongest of
opus, sonnet, haiku that is not a builder family (Fable is accepted anywhere); the PASS then names the trade-off.
"""
from ..api import Result, Status
from botvaerk_gate import qa_model
from ..lib import gates, qa_tier


class ValidateQaTier:
    id = "validate.qa-tier"
    stage = "validate"
    owner = "qa"
    events = frozenset({"pr"})
    requires = frozenset({"pr", "issue", "comments", "changed_files"})

    def run(self, ctx):
        if not ctx.pr:
            return Result(self.id, Status.SKIP, ("no pull request in context",))
        lines = (ctx.pr.get("additions") or 0) + (ctx.pr.get("deletions") or 0) if ctx.pr.get("additions") is not None else None
        t = qa_tier.tier(ctx.changed_files, lines, ctx.config.params(self.id), ctx.config.protected_paths)
        evidence = qa_tier.EVIDENCE.format(t)
        rep = gates.latest_qa_report(ctx.comments)
        qa = gates.QA_BY.search((rep or {}).get("body") or "")
        if qa:
            opus = qa_model.family(qa.group(2)) == "opus"
            built = [b[1] for b in gates.parse_all_built_by(ctx.issue, ctx.comments, ctx.pr.get("body"))]
            if t == "deep":
                problem = qa_model.deep_qa_problem(qa.group(2), built)
                if problem:
                    return Result(self.id, Status.FAIL, (problem,), evidence)
                note = qa_model.deep_qa_note(qa.group(2), built)
                if note:
                    return Result(self.id, Status.PASS, (), evidence + "; " + note)
            if t == "light" and opus:
                return Result(self.id, Status.WARN, (f"light diff: QA on Opus is more than needed; Haiku or Sonnet is enough",), evidence)
        return Result(self.id, Status.PASS, (), evidence)


CHECKS = [ValidateQaTier()]
