"""A PR that is ready for review (not a draft) must not conflict and must carry a QA PASS gate.

Rule (Dad, 2026-12-10): ready for review only when green, conflict-free and independently QA-passed; every other PR
stays a draft. Draft PRs are skipped. Param qa_gates (default none = QA gate not required; set e.g. ["validate→deliver"] to require it): gate
destinations that count as the QA gate; the latest (by created_at) such gate comment on the PR or its issue must have Verdict PASS or WAIVED.
Green CI is judged by build.ci-green and the refresh workflow's guard, which drafts a PR that fails this check.
"""
import re

from ..api import Result, Status
from . import any_gate_comment as gc

DEFAULT_QA_GATES = []
OK_VERDICTS = ("PASS", "WAIVED")


def problems(draft, mergeable, comments, qa_gates):
    """Plain sentences, empty when the PR may stay ready. qa_gates empty = QA gate not required."""
    out = []
    if draft:
        return out
    if mergeable is False:
        out.append("PR conflicts with its base; merge the base into the branch and fix the conflicts")
    if qa_gates:
        latest = None
        for c in sorted(comments or [], key=lambda c: c.get("created_at") or ""):  # PR and issue comments interleave by time
            m = gc.HEAD.search(c.get("body") or "")
            if m and (gc.norm(f"{m.group(1)}→{m.group(2)}") in {gc.norm(g) for g in qa_gates}
                      or gc.norm(m.group(2)) in {gc.norm(g) for g in qa_gates}):
                v = gc.VERDICT.search(c.get("body") or "")
                latest = (v.group(1).upper() if v else None)
        if latest not in OK_VERDICTS:
            out.append("no QA gate comment with Verdict PASS or WAIVED" if latest is None
                       else f"the latest QA gate comment says {latest}, not PASS")
    return out


class ReadyMeansReady:
    id = "build.ready-means-ready"
    stage = "build"
    owner = "flow"
    events = frozenset({"pr", "local"})
    requires = frozenset({"pr", "comments"})

    def run(self, ctx):
        if not ctx.pr:
            return Result(self.id, Status.SKIP, ("no pull request in context",))
        if ctx.pr.get("draft"):
            return Result(self.id, Status.SKIP, ("PR is a draft",))
        params = ctx.config.params(self.id)
        gates = params.get("qa_gates", DEFAULT_QA_GATES)
        found = problems(False, ctx.pr.get("mergeable"), ctx.comments, gates)
        if found:
            return Result(self.id, Status.FAIL, tuple(found + ["convert the PR to draft until this is fixed"]))
        return Result(self.id, Status.PASS, evidence="not a draft, no conflict, QA gate PASS")


CHECKS = [ReadyMeansReady()]
