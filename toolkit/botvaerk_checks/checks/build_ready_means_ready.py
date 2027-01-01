"""A PR that is ready for review (not a draft) must not conflict and must carry a QA PASS gate.

Rule (the owner, 2026-12-10): ready for review only when green, conflict-free and independently QA-passed; every other PR
stays a draft. Draft PRs are skipped. Param qa_gates (default none = QA gate not required; set e.g. ["validate→deliver"] to require it): gate
destinations that count as the QA gate; the latest (by created_at) such gate comment on the PR or its issue must have Verdict PASS or WAIVED.
A diff the check measures as trivial (at most 10 changed lines, 1 file, no protected path; params trivial_max_lines,
protected_paths, default built-ins plus the top-level `protected_paths` of config.json) also passes with a comment containing "QA: self-check (trivial)". Any other change needs the gate comment,
written by a separate thread on a different model than the author's.
Green CI is judged by build.ci-green and the refresh workflow's guard, which drafts a PR that fails this check.
"""
from fnmatch import fnmatchcase

from ..api import Result, Status
from ..lib import protected as paths
from . import any_gate_comment as gc
from .build_protected_path_pure import DEFAULT as PROTECTED

DEFAULT_QA_GATES = []
TRIVIAL_MARK = "QA: self-check (trivial)"
TRIVIAL_MAX_LINES, TRIVIAL_MAX_FILES = 10, 1


def is_trivial(files, lines, protected=PROTECTED, max_lines=TRIVIAL_MAX_LINES, max_files=TRIVIAL_MAX_FILES,
               entries=()):
    """The check itself measures whether a diff is trivial (the author's word does not count): at most max_lines changed
    lines, at most max_files files, none on a protected path. A real change needs a QA gate comment from a separate
    thread on a different model. `entries` are the project's protected paths (lib.protected), on top of `protected`."""
    files = list(files or [])
    return (bool(files) and len(files) <= max_files and lines is not None and 1 <= lines <= max_lines  # 0 lines = binary or empty, not measurable
            and not any(fnmatchcase(f, g) for f in files for g in protected)
            and not any(paths.matches(f, e) for f in files for e in entries))
OK_VERDICTS = ("PASS", "WAIVED")


def problems(draft, mergeable, comments, qa_gates, trivial=False):
    """Plain sentences, empty when the PR may stay ready. qa_gates empty = QA gate not required.
    trivial: the caller measured the diff with is_trivial; only then does the comment "QA: self-check (trivial)" count."""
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
                latest = v.group(1).upper() if v else (latest or "NONE")  # a verdict-less gate comment never resets a verdict
        if latest is None and trivial and any(
                (ln.strip() == TRIVIAL_MARK) for c in comments or [] for ln in (c.get("body") or "").splitlines()):
            return out  # trivial diff, self-check recorded on a line of its own; a FAIL verdict is never overridden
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
        params_prot = params.get("protected_paths") or PROTECTED
        lines = (ctx.pr.get("additions") or 0) + (ctx.pr.get("deletions") or 0) if ctx.pr.get("additions") is not None else None
        trivial = is_trivial(ctx.changed_files, lines, params_prot, params.get("trivial_max_lines", TRIVIAL_MAX_LINES),
                             entries=() if params.get("protected_paths") else ctx.config.protected_paths)
        found = problems(False, ctx.pr.get("mergeable"), ctx.comments, gates, trivial)
        if found:
            return Result(self.id, Status.FAIL, tuple(found + ["convert the PR to draft until this is fixed"]))
        return Result(self.id, Status.PASS, evidence="not a draft, no conflict, QA gate PASS")


CHECKS = [ReadyMeansReady()]
