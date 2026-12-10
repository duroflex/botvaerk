#!/usr/bin/env python3
"""Stage gates for a pull request: test plan, evidence, independent QA report.

Usage:
  python3 scripts/stage_gates.py --repo OWNER/NAME --pr N      (uses `gh api`, token from GH_TOKEN)
  python3 scripts/stage_gates.py --fixture file.json           (offline, no network)
Exit 0 = every gate passes (or is waived by the repo owner), 1 = a gate failed.

Gates:
  test-plan  the issue closed by the PR ('Closes #N') has a 'Test plan' section, or the one-line form
             'Test plan: AC1 unit, AC2 e2e', and every AC names a level: unit, integration or e2e.
  evidence   the PR body has a verification block with pasted output (same logic as check_pr_body.py).
  qa-report  the issue has a comment starting '### QA report' with 'Overall: PASS' (exactly; the template
             line 'PASS | FAIL' and CONCERNS do not pass), a PASS or FAIL
             verdict plus non-empty evidence for every AC, and a 'QA by: <thread> | <model>' line where
             both thread and model (names normalised: case, 'claude-', punctuation ignored) differ from the 'Built by: <thread> | <model>' line (issue body or a
             '### Build plan' comment).
  ci         no check run on the head commit failed or is still running (latest run per workflow and job name:
             the same name in different workflows, e.g. 'check', is judged separately; the stage-gates check
             itself is ignored). Re-run the gate after the QA report is posted.
Only escape: the label 'gate:waived', set by the repo owner. Anyone else's waiver is ignored.
Fixture keys: repo_owner, pr, issue, comments (issue), pr_comments, events, check_runs (a check run may carry
'workflow' or 'check_suite': {id} to tell workflows apart).
"""
import argparse
import json
import re
import subprocess
import sys

from check_pr_body import CLOSE, evidence_ok

LEVELS = ("unit", "integration", "e2e")
WAIVE_LABEL = "gate:waived"
AC_LINE = re.compile(r"^[\s>*\-+|]*\**(AC\s?\d+)\**\s*[:.)\-–—|]", re.I)
HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
LEVEL_WORD = re.compile(r"\b(unit|integration|e2e|end[- ]to[- ]end)\b", re.I)
BUILT_BY = re.compile(r"^[\s>*\-]*\**Built by:\**\s*(.+?)\s*\|\s*(.+?)\s*$", re.I | re.M)
QA_BY = re.compile(r"^[\s>*\-]*\**QA by:\**\s*(.+?)\s*\|\s*(.+?)\s*$", re.I | re.M)
OVERALL = re.compile(r"^[\s>*\-]*\**Overall:\**[ \t]*(.*?)[ \t]*$", re.I | re.M)
ONE_LINE_PLAN = re.compile(r"^[\s>*\-]*\**Test\s*plan:\**[ \t]*(.*)$", re.I)
INLINE_AC = re.compile(r"\bAC\s?\d+\b", re.I)
KEY_LINE = re.compile(r"^[\s>*\-]*\**[A-Za-z][A-Za-z ]{1,30}:")
# The gate's own check run (the job name in the stage-gates workflow); matched exactly, case-insensitively, never by substring.
# Override with --self-check-name.
SELF_CHECK_NAMES = ("stage-gates", "stage gates")
PENDING = ("queued", "in_progress", "waiting", "pending", "requested")
PLAN_HEAD = re.compile(r"test\s*plan", re.I)
AC_HEAD = re.compile(r"acceptance\s*criteria", re.I)


def norm_ac(s):
    return re.sub(r"\s", "", s).upper()


def section(text, head_re):
    """Lines under the first heading matching head_re, up to the next heading of the same or higher level."""
    lines = (text or "").splitlines()
    for i, line in enumerate(lines):
        m = HEADING.match(line)
        if m and head_re.search(m.group(2)):
            level, out = len(m.group(1)), []
            for l in lines[i + 1:]:
                m2 = HEADING.match(l)
                if m2 and len(m2.group(1)) <= level:
                    break
                out.append(l)
            return out
    return None


def level_of(line):
    m = LEVEL_WORD.search(line)
    if not m:
        return None
    w = m.group(1).lower()
    return "e2e" if w.startswith("end") else w


def norm_name(s):
    """Compare thread and model names: lowercase, drop a leading 'claude', keep letters and digits only."""
    return re.sub(r"[^a-z0-9]", "", re.sub(r"^claude[\W_]*", "", (s or "").strip().lower()))


def names_clash(a, b):
    """Two names count as the same when equal after normalising, or one contains the other (non-empty)."""
    a, b = norm_name(a), norm_name(b)
    return a == b or bool(a and b and (a in b or b in a))


def one_line_plan(text):
    """The Spec's one-line form 'Test plan: AC1 unit ..., AC2 e2e ...' (continues until a blank line, heading or 'Key:' line)."""
    lines = (text or "").splitlines()
    for i, line in enumerate(lines):
        m = ONE_LINE_PLAN.match(line)
        if not m:
            continue
        chunk = [m.group(1)]
        for l in lines[i + 1:]:
            if not l.strip() or HEADING.match(l) or KEY_LINE.match(l):
                break
            chunk.append(l)
        flat = " ".join(chunk)
        marks = list(INLINE_AC.finditer(flat))
        acs = {}
        for j, mk in enumerate(marks):
            end = marks[j + 1].start() if j + 1 < len(marks) else len(flat)
            acs[norm_ac(mk.group(0))] = level_of(flat[mk.end():end])
        return acs
    return None


def find_test_plan(issue, comments):
    """Return (ac_levels dict AC->level or None, found bool). Looks in the issue body, then comments.
    Accepts a '## Test plan' section or the one-line 'Test plan: AC1 unit, AC2 e2e' form."""
    for text in [(issue or {}).get("body") or ""] + [c.get("body") or "" for c in comments]:
        one = one_line_plan(text) if section(text, PLAN_HEAD) is None else None
        if one is not None:
            return one, True
        sec = section(text, PLAN_HEAD)
        if sec is not None:
            acs = {}
            for l in sec:
                m = AC_LINE.match(l)
                if m:
                    acs[norm_ac(m.group(1))] = level_of(l[m.end():])
            return acs, True
    return {}, False


def issue_acs(issue):
    sec = section((issue or {}).get("body"), AC_HEAD) or []
    return [norm_ac(m.group(1)) for m in (AC_LINE.match(l) for l in sec) if m]


def check_test_plan(issue, comments):
    if issue is None:
        return ["the PR body has no 'Closes #N', so there is no linked issue to hold a test plan"]
    plan, found = find_test_plan(issue, comments)
    if not found:
        return [f"issue #{issue.get('number')} has no 'Test plan' section"]
    errs = []
    if not plan:
        errs.append("the Test plan has no acceptance-criterion lines (AC1: ..., AC2: ...)")
    errs += [f"test plan {ac} names no level (unit, integration or e2e)" for ac, lv in plan.items() if not lv]
    errs += [f"acceptance criterion {ac} is missing from the test plan" for ac in issue_acs(issue) if ac not in plan]
    return errs


def parse_built_by(issue, comments):
    texts = [(issue or {}).get("body") or ""]
    texts += [c.get("body") or "" for c in comments if (c.get("body") or "").lstrip().lower().startswith("### build plan")]
    for t in texts:
        m = BUILT_BY.search(t)
        if m:
            return m.group(1).strip(), m.group(2).strip()
    return None


def latest_qa_report(comments):
    reports = [c for c in comments if (c.get("body") or "").lstrip().lower().startswith("### qa report")]
    return reports[-1] if reports else None


def real_text(s):
    return bool(re.search(r"[A-Za-z0-9]", re.sub(r"[`<>.\-–—_*]|\.\.\.", "", s or "")))


def parse_verdicts(body):
    """AC -> (verdict, evidence) from table rows '| AC1 | PASS | evidence |' or lines 'AC1: PASS - evidence'."""
    out = {}
    for line in (body or "").splitlines():
        if "|" in line and line.strip().startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) >= 2:
                m = re.match(r"^\**(AC\s?\d+)\b", cells[0], re.I)
                v = re.match(r"^\**(PASS|FAIL)\b", cells[1], re.I)
                if m and v:
                    out[norm_ac(m.group(1))] = (v.group(1).upper(), " ".join(cells[2:]))
                    continue
        m = AC_LINE.match(line)
        if m:
            rest = line[m.end():].strip()
            v = re.match(r"^\**(PASS|FAIL)\b\**\s*[:\-–—|]?\s*(.*)$", rest, re.I)
            if v:
                out[norm_ac(m.group(1))] = (v.group(1).upper(), v.group(2))
    return out


def qa_summary(issue, comments):
    """Facts about the QA report: dict with verdict (PASS/FAIL/MISSING), independent (True/False/None), errs."""
    rep = latest_qa_report(comments)
    if rep is None:
        return {"verdict": "MISSING", "independent": None, "errs": ["issue has no '### QA report' comment"]}
    body, errs = rep.get("body") or "", []
    found = OVERALL.findall(body)
    value = re.sub(r"[*`_\s]", " ", found[-1]).strip().upper() if found else None
    if len(found) > 1:
        verdict, msg = "INVALID", f"QA report has more than one 'Overall:' line ({len(found)}); keep exactly one"
    elif value is None:
        verdict, msg = "MISSING", "QA report has no 'Overall: PASS' line"
    elif value in ("PASS", "FAIL", "CONCERNS"):
        verdict = value
        msg = {"PASS": None, "FAIL": "QA report says 'Overall: FAIL'",
               "CONCERNS": "QA report says 'Overall: CONCERNS', which does not pass the gate: resolve the concerns "
                           "(file issues) and post a report with 'Overall: PASS' or 'Overall: FAIL'"}[value]
    else:
        verdict = "INVALID"
        msg = f"QA report 'Overall:' must be exactly PASS or FAIL, found '{found[-1].strip()}' (template placeholder left in?)"
    if msg:
        errs.append(msg)
    plan, _ = find_test_plan(issue, comments)
    verdicts = parse_verdicts(body)
    for ac in (list(plan) or list(verdicts)):
        v = verdicts.get(ac)
        if not v:
            errs.append(f"QA report has no PASS/FAIL verdict for {ac}")
        else:
            if not real_text(v[1]):
                errs.append(f"QA report has no evidence for {ac}")
            if v[0] == "FAIL":
                errs.append(f"QA report verdict for {ac} is FAIL")
    if not plan and not verdicts:
        errs.append("QA report has no per-criterion verdicts (| AC1 | PASS | evidence |)")
    qa, built = QA_BY.search(body), parse_built_by(issue, comments)
    independent = None
    if not qa:
        errs.append("QA report has no 'QA by: <thread> | <model>' line")
    elif not built:
        errs.append("no 'Built by: <thread> | <model>' line in the issue body or a Build plan comment, so independence cannot be checked")
    else:
        same_t = names_clash(qa.group(1), built[0])
        same_m = names_clash(qa.group(2), built[1])
        independent = not (same_t or same_m)
        if same_t:
            errs.append(f"QA thread '{built[0]}' is the build thread; QA must be a separate thread")
        if same_m:
            errs.append(f"QA model '{built[1]}' is the build model; QA must run on another model")
    return {"verdict": verdict, "independent": independent, "errs": errs}


def check_evidence(pr):
    if evidence_ok((pr or {}).get("body") or ""):
        return []
    return ["PR body has no evidence block (a 'How it was verified' section with pasted run output)"]


def workflow_of(r):
    """Which workflow a check run belongs to: 'workflow'/'workflow_id' (set from the Actions runs list in live
    mode, or in a fixture), else its check suite id ('check_suite': {id} or 'check_suite_id'), else None."""
    for k in ("workflow", "workflow_id"):
        if r.get(k) is not None:
            return ("wf", r[k])
    cs = r.get("check_suite")
    cs = cs.get("id") if isinstance(cs, dict) else cs
    cs = cs if cs is not None else r.get("check_suite_id")
    return ("suite", cs) if cs is not None else None


def latest_per_name(check_runs):
    """Keep only the newest check run per (workflow, name) (a re-run supersedes the earlier run), by start time then id.
    The same name in different workflows (six workflows each with a job 'check') stays separate."""
    latest = {}
    for r in check_runs:
        key = (r.get("started_at") or r.get("completed_at") or "", r.get("id") or 0)
        n = (workflow_of(r), r.get("name", "?"))
        if n not in latest or key >= latest[n][0]:
            latest[n] = (key, r)
    return [r for _, r in latest.values()]


def workflow_key(run):
    """Workflow identity of an Actions run (workflow_id, else path, else name); a run without any is its own workflow."""
    for k in ("workflow_id", "path", "name"):
        if run.get(k) is not None:
            return run[k]
    return ("run", run.get("id"))


def latest_runs_per_workflow(workflow_runs):
    """Actions runs, keeping only the latest run (highest id, then run_attempt) of each workflow."""
    best = {}
    for r in workflow_runs:
        k = workflow_key(r)
        rank = (r.get("id") or 0, r.get("run_attempt") or 0)
        if k not in best or rank >= best[k][0]:
            best[k] = (rank, r)
    return [r for _, r in best.values()]


def scope_check_runs(check_runs, workflow_runs):
    """Live mode: map each check run to its workflow through the Actions runs of the head sha (check_suite_id, or the
    run id in details_url for earlier attempts), drop runs of superseded workflow runs, and tag the rest with 'workflow'.
    Check runs that match no Actions run (other apps) are kept as they are."""
    by_suite = {r["check_suite_id"]: r for r in workflow_runs if r.get("check_suite_id") is not None}
    by_id = {r.get("id"): r for r in workflow_runs}
    newest = {workflow_key(r): r.get("id") for r in latest_runs_per_workflow(workflow_runs)}
    out = []
    seen = set()
    for c in check_runs:
        suite = workflow_of(c)
        run = by_suite.get(suite[1]) if suite and suite[0] == "suite" else None
        if run is None:
            m = re.search(r"/actions/runs/(\d+)", c.get("details_url") or "")
            run = by_id.get(int(m.group(1))) if m else None
        if run is None:
            out.append(c)
            continue
        k = workflow_key(run)
        if newest[k] != run.get("id"):
            continue
        seen.add(run.get("id"))
        out.append(dict(c, workflow=k))
    # A newest run that is still queued/in progress and has no check runs yet must not let the older (failed) run
    # disappear silently: report it as pending.
    for r in latest_runs_per_workflow(workflow_runs):
        if r.get("status") in PENDING and r.get("id") not in seen:
            out.append({"id": 0, "name": r.get("name") or f"workflow {workflow_key(r)}", "status": r.get("status"),
                        "conclusion": None, "workflow": workflow_key(r)})
    return out


def check_ci(check_runs, skip=None):
    skip = {n.lower() for n in (SELF_CHECK_NAMES if skip is None else skip)}
    errs = []
    for r in latest_per_name(check_runs):
        name = r.get("name") or "?"
        if name.lower() in skip:
            continue
        if r.get("status") in PENDING:
            errs.append(f"check run not finished on the head commit: {name} ({r.get('status')}); re-run the gate when it is done")
        elif r.get("conclusion") in ("failure", "timed_out", "cancelled", "action_required"):
            errs.append(f"check run failed on the head commit: {name}")
    return errs


def linked_issue_number(pr):
    nums = sorted(set(CLOSE.findall((pr or {}).get("body") or "")), key=int)
    return int(nums[0]) if nums else None


def label_names(obj):
    return {(l.get("name") if isinstance(l, dict) else l or "").lower() for l in (obj or {}).get("labels", [])}


def waiver(ctx):
    """Dict: present, by, valid (set by the repo owner), reason."""
    pr, issue = ctx.get("pr") or {}, ctx.get("issue") or {}
    if WAIVE_LABEL not in label_names(pr) | label_names(issue):
        return {"present": False}
    events = [e for e in ctx.get("events", []) if e.get("event") == "labeled"
              and ((e.get("label") or {}).get("name") or "").lower() == WAIVE_LABEL]
    events.sort(key=lambda e: e.get("created_at") or "")
    by = ((events[-1].get("actor") or {}).get("login") if events else None)
    owner = (ctx.get("repo_owner") or "").lower()
    valid = bool(by) and by.lower() == owner
    comments = [c for c in ctx.get("pr_comments", []) + ctx.get("comments", [])
                if by and (c.get("user") or {}).get("login", "").lower() == by.lower()]
    comments.sort(key=lambda c: c.get("created_at") or "")
    reason = (comments[-1].get("body") or "").strip() if comments else ""
    if not reason:
        reason = f"no comment; label added by event on {events[-1].get('created_at')}" if events else "no label event found"
    return {"present": True, "by": by or "unknown", "valid": valid, "reason": reason, "owner": ctx.get("repo_owner")}


def evaluate(ctx):
    """Return (results, waiver). results: list of (gate, status PASS|FAIL|WAIVED, [messages])."""
    pr = ctx.get("pr") or {}
    num = linked_issue_number(pr)
    issue = ctx.get("issue") if num is not None else None
    comments = ctx.get("comments", [])
    qa = qa_summary(issue, comments) if issue is not None else {"errs": ["no linked issue, so no QA report"]}
    raw = [("test-plan", check_test_plan(issue, comments)), ("evidence", check_evidence(pr)),
           ("qa-report", qa["errs"]), ("ci", check_ci(ctx.get("check_runs", [])))]
    w = waiver(ctx)
    ok_waiver = w.get("present") and w.get("valid")
    results = [(g, ("PASS" if not e else "WAIVED" if ok_waiver else "FAIL"), e) for g, e in raw]
    return results, w


def render(results, w):
    lines = []
    for g, status, errs in results:
        lines.append(f"[{status}] {g}")
        lines += [f"    - {e}" for e in errs]
    if w.get("present"):
        if w["valid"]:
            lines.append(f"waiver: {WAIVE_LABEL} set by {w['by']} (repo owner), reason: {w['reason']}")
        else:
            lines.append(f"waiver ignored: {WAIVE_LABEL} was set by {w['by']}, not the repo owner {w.get('owner')}; reason given: {w['reason']}")
    failed = [g for g, s, _ in results if s == "FAIL"]
    lines.append("RESULT: FAIL (" + ", ".join(failed) + ")" if failed else "RESULT: PASS")
    return "\n".join(lines)


# ---- GitHub access (REST through `gh api`, token from GH_TOKEN) ----

def gh_api(path):
    r = subprocess.run(["gh", "api", path], capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"gh api {path} failed: {r.stderr.strip()}")
    return json.loads(r.stdout)


def gh_list(path, key=None):
    out, page = [], 1
    while True:
        data = gh_api(f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
        items = data.get(key, []) if key else data
        out += items
        if len(items) < 100:
            return out
        page += 1


def fetch_pr_context(repo, pr_number, pr=None):
    pr = pr or gh_api(f"repos/{repo}/pulls/{pr_number}")
    ctx = {"repo_owner": repo.split("/")[0], "pr": pr}
    num = linked_issue_number(pr)
    ctx["issue"] = gh_api(f"repos/{repo}/issues/{num}") if num is not None else None
    ctx["comments"] = gh_list(f"repos/{repo}/issues/{num}/comments") if num is not None else []
    ctx["pr_comments"] = gh_list(f"repos/{repo}/issues/{pr['number']}/comments")
    ctx["events"] = gh_list(f"repos/{repo}/issues/{pr['number']}/events")
    if num is not None:
        ctx["events"] += gh_list(f"repos/{repo}/issues/{num}/events")
    sha = (pr.get("head") or {}).get("sha")
    ctx["check_runs"] = gh_list(f"repos/{repo}/commits/{sha}/check-runs", "check_runs") if sha else []
    if sha:
        ctx["check_runs"] = scope_check_runs(ctx["check_runs"], gh_list(f"repos/{repo}/actions/runs?head_sha={sha}", "workflow_runs"))
    return ctx


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo", help="OWNER/NAME")
    ap.add_argument("--pr", type=int, help="pull request number")
    ap.add_argument("--fixture", help="JSON file with the PR context (offline)")
    ap.add_argument("--self-check-name", action="append",
                    help="name of the gate's own check run, ignored by the ci gate (exact, case-insensitive; repeatable)")
    a = ap.parse_args(argv)
    if a.self_check_name:
        global SELF_CHECK_NAMES
        SELF_CHECK_NAMES = tuple(a.self_check_name)
    if a.fixture:
        with open(a.fixture) as f:
            ctx = json.load(f)
        if a.repo and not ctx.get("repo_owner"):
            ctx["repo_owner"] = a.repo.split("/")[0]
    elif a.repo and a.pr:
        ctx = fetch_pr_context(a.repo, a.pr)
    else:
        ap.error("give --repo and --pr, or --fixture")
    results, w = evaluate(ctx)
    print(render(results, w))
    return 1 if any(s == "FAIL" for _, s, _ in results) else 0


if __name__ == "__main__":
    sys.exit(main())
