"""Pure parsing and judging logic shared by the stage-gate checks (ready.test-plan, validate.qa-report, build.ci-green).

No network, no argparse, no waivers: the engine fetches the context and applies waivers.
"""
import re

LEVELS = ("unit", "integration", "e2e")
AC_LINE = re.compile(r"^[\s>*\-+|]*(?:\[[ xX]\][\s*]*)?\**(AC\s?\d+)\**\s*[:.)\-–—|]", re.I)
HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
LEVEL_WORD = re.compile(r"\b(unit|integration|e2e|end[- ]to[- ]end)\b", re.I)
BUILT_BY = re.compile(r"^[\s>*\-]*\**Built by:\**\s*(.+?)\s*\|\s*(.+?)\s*$", re.I | re.M)
QA_BY = re.compile(r"^[\s>*\-]*\**QA by:\**\s*(.+?)\s*\|\s*(.+?)\s*$", re.I | re.M)
OVERALL = re.compile(r"^[\s>*\-]*\**Overall:\**[ \t]*(.*?)[ \t]*$", re.I | re.M)
ONE_LINE_PLAN = re.compile(r"^[\s>*\-]*\**Test\s*plan:\**[ \t]*(.*)$", re.I)
INLINE_AC = re.compile(r"\bAC\s?\d+\b", re.I)
KEY_LINE = re.compile(r"^[\s>*\-]*\**[A-Za-z][A-Za-z ]{1,30}:")
# The gate's own check runs (stage-gates job, toolkit workflow job "toolkit pr"); matched exactly, never by substring.
SELF_CHECK_NAMES = ("stage-gates", "stage gates", "toolkit pr")
PENDING = ("queued", "in_progress", "waiting", "pending", "requested")
FAILED = ("failure", "timed_out", "cancelled", "action_required", "stale", "startup_failure")
# A workflow run ending so without any check run never ran its jobs: always a finding. (failure, timed_out and
# action_required without jobs can be runs parked for approval; they count only for a workflow seen unfinished.)
NEVER_RAN = ("cancelled", "startup_failure", "stale")
PLAN_HEAD = re.compile(r"test\s*plan", re.I)
AC_HEAD = re.compile(r"acceptance\s*criteria", re.I)
BRANCH_ISSUE = re.compile(r"^claude/[A-Za-z]+-(\d+)(?:-|$)")
BODY_CLOSES = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s*:?\s+#(\d+)", re.IGNORECASE)
AC_ID = re.compile(r"AC\s?\d+[A-Za-z]*\b", re.I)
LINE_RESULT = re.compile(r"([*`_~]*(?:PASS|FAIL)[*`_~]*)(?:$|\s*[:|–—]|\s+-(?=\s|$))[\s*]*(.*)$", re.I)
AC_ROW = "'| AC1 | PASS | <pasted real output> |'"


def linked_issue_number(head_ref, pr_body):
    """The PR's issue: the number in the branch name wins, else the first 'Closes #N' (or Fixes/Resolves) in the body."""
    m = BRANCH_ISSUE.match(head_ref or "") or BODY_CLOSES.search(pr_body or "")
    return int(m.group(1)) if m else None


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


def strip_fences(text):
    """Drop fenced code blocks; an unclosed fence runs to the end of the text."""
    out, fence = [], None
    for line in (text or "").splitlines():
        m = re.match(r"^\s*(`{3,}|~{3,})", line)
        if fence is None:
            if m:
                fence = m.group(1)
            else:
                out.append(line)
        elif m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not line.strip()[len(m.group(1)):].strip():
            fence = None
    return "\n".join(out)


def parse_built_by(issue, comments, pr_body=None):
    texts = [(issue or {}).get("body") or ""]
    texts += [c.get("body") or "" for c in comments if (c.get("body") or "").lstrip().lower().startswith("### build plan")]
    texts.append(pr_body or "")
    for t in texts:
        m = BUILT_BY.search(strip_fences(t))
        if m:
            return m.group(1).strip(), m.group(2).strip()
    return None


# A QA report starts with `### QA report`; one short role-tag line before it (e.g. "🔍 QA", which project rules require) is allowed.
QA_START = re.compile(r"\A\s*(?:[^\s#][^\n]{0,39}\n\s*)?### qa report\b", re.I)


def is_qa_report(body):
    return bool(QA_START.match(body or ""))


def _placeholder(s):
    s = (s or "").strip()
    return not re.search(r"[A-Za-z0-9]", s) or (s.startswith("<") and s.endswith(">"))


def parse_all_built_by(issue, comments, pr_body=None):
    """Every real `Built by: <thread> | <model>` (thread, model) pair, deduplicated, in reading order: issue body, Build plan
    comments, PR body; several lines in one text all count. Placeholders and fenced code are skipped."""
    texts = [(issue or {}).get("body") or ""]
    texts += [c.get("body") or "" for c in comments if (c.get("body") or "").lstrip().lower().startswith("### build plan")]
    texts.append(pr_body or "")
    out = []
    for t in texts:
        for m in BUILT_BY.finditer(strip_fences(t)):
            pair = (m.group(1).strip(), m.group(2).strip())
            if not _placeholder(pair[0]) and not _placeholder(pair[1]) and pair not in out:
                out.append(pair)
    return out


def latest_qa_report(comments):
    reports = [c for c in comments if is_qa_report(c.get("body"))]
    return reports[-1] if reports else None


PLACEHOLDER_EVIDENCE = frozenset({
    "pasted output", "pasted output here", "pasted real output", "pasted real output, metric, log",
    "output", "evidence", "tbd", "todo", "n/a", "none", "...", "-", "",
})


def real_text(s):
    """True if s holds real evidence. Not real: no alphanumeric character, or the whole text is a template
    placeholder phrase (PLACEHOLDER_EVIDENCE, e.g. 'pasted output', 'TBD') once wrapping brackets/backticks/quotes
    (<>[](){}`'") and trailing punctuation are stripped; case and inner whitespace are ignored. The same words
    inside longer text ('<3 passed>', 'output: 3 passed') stay real."""
    t = (s or "").strip()
    t = re.sub(r"\s+", " ", t.strip("<>[](){}`'\" \t\n")).strip().rstrip(".,;:!?").strip().lower()
    if t in PLACEHOLDER_EVIDENCE:
        return False
    return bool(re.search(r"[A-Za-z0-9]", s or ""))


def _exact_result(cell):
    """PASS or FAIL when the cell is exactly that word (Markdown emphasis aside), else None."""
    value = cell.strip("*`_~ \t").upper()
    return value if value in ("PASS", "FAIL") else None


def parse_verdicts(body):
    """Every per-criterion row, in reading order, as (AC, result, evidence, raw result): table rows '| AC1 | PASS | evidence |'
    or lines 'AC1: PASS - evidence'. `result` is None when the result is not exactly PASS or FAIL."""
    out = []
    for line in (body or "").splitlines():
        text = line.strip()
        cells = [c.strip() for c in text.strip("|").split("|")]
        first = re.sub(r"[*`_~]", "", cells[0]).strip()
        ac = AC_ID.match(first)
        # a table row: with a leading pipe anything may follow the id ('AC1 (login)'), without one the cell is only the id
        if ac and (text.startswith("|") or (len(cells) > 1 and ac.group(0) == first)):
            raw = cells[1] if len(cells) > 1 else ""
            out.append((norm_ac(ac.group(0)), _exact_result(raw), " ".join(cells[2:]), raw))
            continue
        m = AC_LINE.match(line)
        if m:
            rest = re.sub(r"^\*+\s+", "", line[m.end():].strip())   # '**AC1:** PASS'
            if not re.match(r"[*`_~]*(PASS|FAIL)\b", rest, re.I):
                continue   # prose about the criterion, not a row
            v = LINE_RESULT.match(rest)
            result, evidence = (_exact_result(v.group(1)), v.group(2)) if v else (None, "")
            if _exact_result(evidence):   # 'PASS | FAIL', the template left in
                result = None
            out.append((norm_ac(m.group(1)), result, evidence, rest))
    return out


def ac_errors(issue, comments, body):
    """Per-criterion findings of the QA report `body` (the one rule validate.qa-report and the merge gate share). Every
    criterion of the test plan and of the issue's acceptance criteria (without either: at least one row) has one row, exactly PASS, with real evidence. A second row for a criterion, a row for a criterion the issue
    does not have, and any other result are refused."""
    plan, _ = find_test_plan(issue, comments)
    listed = issue_acs(issue)
    required = list(dict.fromkeys(list(plan) + listed))
    known = set(required)
    rows, errs = {}, []
    for ac, result, evidence, raw in parse_verdicts(body):
        rows.setdefault(ac, []).append((result, evidence, raw))
    for ac in required:
        if ac not in rows:
            errs.append(f"QA report has no PASS/FAIL verdict for {ac}: add a table row {AC_ROW.replace('AC1', ac)}")
    for ac, found in rows.items():
        if known and ac not in known:
            errs.append(f"QA report has a row for {ac}, which is not in the test plan or the issue's acceptance "
                        "criteria: remove it or add the criterion to the plan")
        if len(found) > 1:
            errs.append(f"QA report has {len(found)} rows for {ac}: keep exactly one")
        for result, evidence, raw in found:
            if result is None:
                errs.append(f"QA report result for {ac} must be exactly PASS or FAIL, found '{raw}'")
                continue
            if not real_text(evidence):
                errs.append(f"QA report has no evidence for {ac}: paste the real output in its row")
            if result == "FAIL":
                errs.append(f"QA report verdict for {ac} is FAIL")
    if not required and not rows:
        errs.append(f"QA report has no per-criterion verdicts: add one table row per acceptance criterion, {AC_ROW}")
    return errs


def qa_summary(issue, comments, pr_body=None):
    """Facts about the QA report: dict with verdict (PASS/FAIL/MISSING), independent (True/False/None), errs."""
    rep = latest_qa_report(comments)
    if rep is None:
        return {"verdict": "MISSING", "independent": None, "errs": ["no '### QA report' comment (the first line may be one short role-tag such as '🔍 QA'; needs: Overall line, "
                                                      "per-AC rows, 'QA by:' and 'Built by:' lines)"]}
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
    errs += ac_errors(issue, comments, body)
    qa, builders = QA_BY.search(body), parse_all_built_by(issue, comments, pr_body)
    independent = None
    if not qa:
        errs.append("QA report has no 'QA by: <thread> | <model>' line")
    elif not builders:
        errs.append("no 'Built by: <thread> | <model>' line in the issue body, PR body or a Build plan comment, so independence cannot be checked")
    else:
        independent = True
        for b_thread, b_model in builders:
            same_t = names_clash(qa.group(1), b_thread)
            same_m = names_clash(qa.group(2), b_model)
            if same_t or same_m:
                independent = False
            if same_t:
                errs.append(f"QA thread '{b_thread}' is the build thread; QA must be a separate thread")
            if same_m:
                errs.append(f"QA model '{b_model}' is the build model; QA must run on another model")
    return {"verdict": verdict, "independent": independent, "errs": errs}


def workflow_of(r):
    """Which workflow a check run belongs to: 'workflow'/'workflow_id' (set by scope_check_runs or a fixture), else
    its check suite id ('check_suite': {id} or 'check_suite_id'), else None."""
    for k in ("workflow", "workflow_id"):
        if r.get(k) is not None:
            return ("wf", r[k])
    cs = r.get("check_suite")
    cs = cs.get("id") if isinstance(cs, dict) else cs
    cs = cs if cs is not None else r.get("check_suite_id")
    return ("suite", cs) if cs is not None else None


def latest_per_name(check_runs):
    """Keep only the newest check run per (workflow, name) (a re-run supersedes the earlier run), by start time then id.
    The same name in different workflows stays separate."""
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
    """Actions runs, keeping only the latest run (highest id, then run_attempt) of each workflow. A cancelled latest run
    gives way to its twin from the same second (the merge bot's rule, see botvaerk_merge_bot.same_second_twin)."""
    from botvaerk_merge_bot import same_second_twin
    best = {}
    for r in workflow_runs:
        k = workflow_key(r)
        rank = (r.get("id") or 0, r.get("run_attempt") or 0)
        if k not in best or rank >= best[k][0]:
            best[k] = (rank, r)
    return [same_second_twin(r, workflow_runs) for _, r in best.values()]


def scope_check_runs(check_runs, workflow_runs):
    """Map each check run to its workflow through the Actions runs of the head sha (check_suite_id, or the run id in
    details_url for earlier attempts), drop runs of superseded workflow runs, and tag the rest with 'workflow'.
    Check runs that match no Actions run (other apps) are kept as they are. An unfinished newest run none of whose check
    runs is unfinished is added as a pending entry."""
    by_suite = {r["check_suite_id"]: r for r in workflow_runs if r.get("check_suite_id") is not None}
    by_id = {r.get("id"): r for r in workflow_runs}
    newest = {workflow_key(r): r.get("id") for r in latest_runs_per_workflow(workflow_runs)}
    out, busy = [], set()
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
        if c.get("status") in PENDING:
            busy.add(run.get("id"))
        out.append(dict(c, workflow=k))
    # A newest run that is still queued/in progress is not finished even when all its check runs are: jobs behind
    # `needs:` have none yet (and a run without any must not let the older, failed run disappear silently). An
    # unfinished check run already says so. The entry has its own key: a finished job of that name must not replace it.
    for r in latest_runs_per_workflow(workflow_runs):
        if r.get("status") in PENDING and r.get("id") not in busy:
            out.append({"id": 0, "name": r.get("name") or f"workflow {workflow_key(r)}", "status": r.get("status"),
                        "conclusion": None, "workflow": ("run", workflow_key(r))})
    return out


def check_test_plan(issue, comments):
    """Findings for the issue's Test plan (empty list = pass)."""
    plan, found = find_test_plan(issue, comments)
    if not found:
        return [f"issue #{issue.get('number')} has no 'Test plan' section"]
    errs = []
    if not plan:
        errs.append("the Test plan has no acceptance-criterion lines (AC1: ..., AC2: ...)")
    errs += [f"test plan {ac} names no level (unit, integration or e2e)" for ac, lv in plan.items() if not lv]
    errs += [f"acceptance criterion {ac} is missing from the test plan" for ac in issue_acs(issue) if ac not in plan]
    return errs


def ci_findings(check_runs, workflow_runs=(), skip=SELF_CHECK_NAMES, ignore=()):
    """(unfinished, message) for every failed or unfinished latest-per-(workflow, name) check run, ignoring the gate's own
    runs (`skip`, case-insensitive) and the names in `ignore` (exact)."""
    skip = {n.lower() for n in skip}
    out = []
    for r in latest_per_name(scope_check_runs(check_runs, list(workflow_runs))):
        name = r.get("name") or "?"
        if name.lower() in skip or name in ignore:
            continue
        if r.get("status") in PENDING:
            out.append((True, f"check run not finished on the head commit: {name} ({r.get('status')}); "
                              "re-run the check when it is done"))
        elif r.get("conclusion") in FAILED:
            out.append((False, f"check run failed on the head commit: {name}"))
    return out


def check_ci(check_runs, workflow_runs=(), skip=SELF_CHECK_NAMES):
    """The messages of ci_findings (empty list = pass)."""
    return [m for _, m in ci_findings(check_runs, workflow_runs, skip)]


def unfinished_workflows(workflow_runs):
    """Keys of the workflows whose newest Actions run is not finished."""
    return {workflow_key(r) for r in latest_runs_per_workflow(workflow_runs) if r.get("status") in PENDING}


def ended_without_check_runs(check_runs, workflow_runs, waited=(), ignore=()):
    """Findings for workflows whose newest run ended unsuccessfully without any check run (cancelled or broken before a
    job started): nothing else would report them. Any workflow for NEVER_RAN, one in `waited` (keys seen unfinished) for
    every FAILED conclusion."""
    have = {c.get("workflow") for c in scope_check_runs(check_runs, list(workflow_runs))}
    return [f"workflow run failed on the head commit before any check run: {r.get('name') or workflow_key(r)}"
            for r in latest_runs_per_workflow(workflow_runs)
            if workflow_key(r) not in have and r.get("name") not in ignore
            and r.get("conclusion") in (FAILED if workflow_key(r) in waited else NEVER_RAN)]
