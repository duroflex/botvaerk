"""Where a merged change waited: minutes per phase of one PR, and their median and p85 over many. Pure: no network, no clock.

Inputs are GitHub REST dicts: the pull request, its commits, issue events, issue comments and the check runs of its final head.
A phase that cannot be measured (a missing end, or an end before its start) is None and shown as 'n/a', never a guess.
"""
import re
import statistics

from botvaerk_checks.lib.flow import percentile, ts
from botvaerk_checks.lib.gates import is_qa_report
from botvaerk_gate.merge_gate import VERDICT, trusted

PHASES = ("build", "review", "hand-over", "merge")
# The checks a PR must pass to land. Other runs (merge gate, labels, cleanup, wake) run again later or after the merge,
# so counting every run would stretch the time. A project whose checks have other names gets 'n/a'.
CHECK_NAMES = ("repo checks", "gitleaks")


def _minutes(start, end):
    if not start or not end:
        return None
    m = (ts(end) - ts(start)).total_seconds() / 60
    return m if m >= 0 else None


def _passes(body):
    """As the merge gate reads it: at least one 'Overall:'/'Verdict:' line, and every one exactly PASS."""
    return {re.sub(r"[*`_\s]+", " ", v).strip().upper() for _, v in VERDICT.findall(body or "")} == {"PASS"}


def check_minutes(check_runs):
    """Minutes during which a run named in CHECK_NAMES was running on the final head: the union of the run intervals, so
    parallel runs count once and the idle time before a re-run does not count.
    None without such a run, or while one is not completed."""
    runs = [r for r in check_runs if r.get("name") in CHECK_NAMES]
    if not runs or not all(r.get("started_at") and r.get("completed_at") for r in runs):
        return None
    total, until = 0.0, None
    for start, end in sorted((ts(r["started_at"]), ts(r["completed_at"])) for r in runs):
        start = max(start, until) if until else start
        if end > start:
            total += (end - start).total_seconds() / 60
            until = end
    return total


def phases(pr, commits, events, comments):
    """{phase: minutes or None} for PHASES, plus 'qa_rounds' (the number of trusted QA reports).
    build: first commit (author date) to PR opened. review: opened to the last passing QA report. hand-over: that report
    to the last time `merge:ready` was set. merge: that label to merged. A report or label dated before the PR was opened
    would overlap the build, so the phase that starts there is None."""
    opened = pr.get("created_at")
    authored = [d for d in (((c.get("commit") or {}).get("author") or {}).get("date") for c in commits) if d]
    reports = [c for c in comments if trusted(c) and is_qa_report(c.get("body"))]
    passed = max((c["created_at"] for c in reports if _passes(c.get("body"))), key=ts, default=None)
    ready = max((e["created_at"] for e in events
                 if e.get("event") == "labeled" and (e.get("label") or {}).get("name") == "merge:ready"), key=ts, default=None)
    after_open = lambda t: t if t and opened and ts(t) >= ts(opened) else None
    return {"build": _minutes(min(authored, key=ts, default=None), opened),
            "review": _minutes(opened, passed),
            "hand-over": _minutes(after_open(passed), ready),
            "merge": _minutes(after_open(ready), pr.get("merged_at")),
            "qa_rounds": len(reports)}


def _shown(m):
    return "n/a" if m is None else f"{m:.1f}"


def render_pr(number, p, checks):
    return "\n".join([f"## Change waits: PR #{number}", "", "| Phase | Minutes |", "|---|---|",
                      *(f"| {k} | {_shown(p[k])} |" for k in PHASES), "",
                      f"QA rounds: {p['qa_rounds']}. Automated checks on the final head: {_shown(checks)} minutes."])


def render_table(measured):
    """Markdown lines over the phases of many PRs ([] for none). Each phase counts only the PRs where it could be measured."""
    if not measured:
        return []
    lines = [f"### Change waits: {len(measured)} PRs merged in the last 7 days", "",
             "| Phase | Median (minutes) | p85 (minutes) | PRs measured |", "|---|---|---|---|"]
    medians = {}
    for k in PHASES:
        v = [p[k] for p in measured if p[k] is not None]
        if v:
            medians[k] = statistics.median(v)
        lines.append(f"| {k} | {_shown(medians.get(k))} | {_shown(percentile(v, 85))} | {len(v)} |")
    if medians:
        worst = max(medians, key=medians.get)
        lines += ["", f"The largest median wait is in **{worst}** ({medians[worst]:.1f} minutes)."]
    return lines
