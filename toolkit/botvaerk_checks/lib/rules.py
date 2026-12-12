"""Pure logic for `.botvaerk/rules.json`: the project's declared rules and why one is not alive.

A rule is alive when it was decided somewhere real, something enforces it, that thing exists and is wired into a
workflow, it really ran (a real Actions run link), the run is recent, and the run link was posted where the
decision was made. No network and no clock of its own: the caller passes `today` (a UTC date) and the callbacks
that look at files and runs. Schema: toolkit/schema/rules.v1.json.
"""
import datetime
import re

from .. import roles, strict_json

PATH = ".botvaerk/rules.json"
DEFAULT_MAX_AGE_DAYS = 30
MAX_AGE_LIMIT = 365
URL = re.compile(r"^https?://\S+$")
RUN_URL = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/actions/runs/([0-9]+)(?:/attempts/[0-9]+)?/?$")
ADR_PATH = re.compile(r"^(?!/)(?!.*\.\.)[A-Za-z0-9_./-]+\.md$")
NONE_RECORDED = "none-recorded"
TOP_FIELDS = {"rules"}
FIELDS = {"id", "role", "decision", "decided_on", "enforced_by", "evidence_run", "run_posted_at", "run_posted_on",
          "last_run", "max_age_days"}
ENFORCERS = ("check", "workflow")

NO_DECISION = "no-decision"
DECISION_NONE = "decision-none-recorded"  # a warning, not a failure
NO_ENFORCEMENT = "no-enforcement"
ENFORCER_MISSING = "enforcer-missing"
NOT_WIRED = "not-wired"
NO_RUN = "no-run"
FUTURE_RUN = "future-run"
RUN_UNVERIFIED = "run-unverified"
RUN_BEFORE_DECISION = "run-before-decision"
STALE = "stale-run"
RUN_NOT_POSTED = "run-not-posted"
WARN_FLAGS = frozenset({DECISION_NONE})


class RulesError(ValueError):
    pass


def parse_date(value):
    """UTC date of 'YYYY-MM-DD' or of an ISO timestamp ('2026-12-01T23:00:00+14:00', 'Z', no zone = UTC). None if unreadable."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    try:
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
            return datetime.date.fromisoformat(text)
        stamp = datetime.datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith("Z") else text)
    except ValueError:
        return None
    if stamp.tzinfo is not None:
        stamp = stamp.astimezone(datetime.timezone.utc)
    return stamp.date()


def utc_today():
    return datetime.datetime.now(datetime.timezone.utc).date()


def _bad(rid, what):
    return RulesError(f"{PATH}: rule '{rid}' {what}")


def parse(text):
    """Return the rules list. Raises RulesError for unreadable JSON or a malformed rule."""
    try:
        data = strict_json.loads(text)
    except (ValueError, RecursionError) as e:
        raise RulesError(f"{PATH} is not valid JSON: {e}") from e
    rules = data.get("rules") if isinstance(data, dict) else None
    if not isinstance(rules, list):
        raise RulesError(f'{PATH} must be an object {{"rules": [...]}}')
    unknown_top = sorted(set(data) - TOP_FIELDS)
    if unknown_top:
        raise RulesError(f"{PATH}: unknown top-level keys: {', '.join(unknown_top)}; only 'rules' is allowed")
    seen = set()
    for i, r in enumerate(rules):
        if not isinstance(r, dict) or not isinstance(r.get("id"), str) or not r["id"].strip():
            raise RulesError(f"{PATH}: rule #{i + 1} needs a text id")
        rid = r["id"]
        if rid in seen:
            raise RulesError(f"{PATH}: duplicate rule id '{rid}'")
        seen.add(rid)
        unknown = sorted(set(r) - FIELDS)
        if unknown:
            raise _bad(rid, f"has unknown fields: {', '.join(unknown)}")
        if r.get("role") not in roles.ROLE_IDS:
            raise _bad(rid, f"has unknown role {r.get('role')!r}; use exactly one of: {', '.join(sorted(roles.ROLE_IDS))}")
        by = r.get("enforced_by")
        if by is not None:
            if not isinstance(by, dict) or set(by) - set(ENFORCERS) or not all(isinstance(v, str) for v in by.values()):
                raise _bad(rid, 'enforced_by must be {"check": "<id>"} and/or {"workflow": "<path>"}')
        if "max_age_days" in r:
            m = r["max_age_days"]
            if not isinstance(m, int) or isinstance(m, bool) or not 1 <= m <= MAX_AGE_LIMIT:
                raise _bad(rid, f"max_age_days must be a whole number from 1 to {MAX_AGE_LIMIT}, got {m!r}")
        for key in ("decided_on", "run_posted_on"):
            if key in r and parse_date(r[key]) is None:
                raise _bad(rid, f"{key} must be a date (YYYY-MM-DD), got {r[key]!r}")
    return rules


def check_default_max_age(value):
    """The params default_max_age_days. Returns it, or raises RulesError for a value that is not a whole number 1..365."""
    if value is None:
        return DEFAULT_MAX_AGE_DAYS
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= MAX_AGE_LIMIT:
        raise RulesError(f"params default_max_age_days must be a whole number from 1 to {MAX_AGE_LIMIT}, got {value!r}")
    return value


def _text(value):
    return value if isinstance(value, str) and value.strip() else ""


def enforcers(rule):
    """[(kind, name)] of everything that enforces the rule, in the order check, workflow."""
    by = rule.get("enforced_by")
    by = by if isinstance(by, dict) else {}
    return [(k, by[k]) for k in ENFORCERS if _text(by.get(k))]


def decision_kind(rule):
    """('url'|'adr'|'none'|'missing'|'invalid', value)."""
    d = rule.get("decision")
    if d == NONE_RECORDED:
        return "none", d
    if not _text(d):
        return "missing", ""
    if URL.match(d):
        return "url", d
    if ADR_PATH.match(d):
        return "adr", d
    return "invalid", d


def flags(rule, check_exists, check_wired, workflow_problem, today, default_max_age=DEFAULT_MAX_AGE_DAYS,
          verify_run=None, adr_exists=None):
    """Return [(flag, sentence)] for one rule; empty means alive. Each sentence says how to fix.

    check_exists(id) -> bool; check_wired(id) -> list of workflow paths that invoke it; workflow_problem(path) -> None or
    why the path is no workflow; verify_run(rule, workflow_paths) -> list of problems, or None when offline;
    adr_exists(path) -> bool (None = not checked)."""
    rid, out, wired = rule["id"], [], []
    kind, value = decision_kind(rule)
    if kind == "missing":
        out.append((NO_DECISION, f"rule '{rid}' has no decision; set decision to the issue, ADR or PR link where it was decided"))
    elif kind == "invalid":
        out.append((NO_DECISION, f"rule '{rid}' has decision {value!r}, which is not a link or an ADR path (docs/adr/....md)"))
    elif kind == "adr" and adr_exists is not None and not adr_exists(value):
        out.append((NO_DECISION, f"rule '{rid}' decision names ADR '{value}', which does not exist; fix the path"))
    elif kind == "none":
        out.append((DECISION_NONE, f"rule '{rid}' records no decision ({NONE_RECORDED}); record the issue, ADR or PR where it was agreed"))
    pairs = enforcers(rule)
    if not pairs:
        out.append((NO_ENFORCEMENT, f"rule '{rid}' has no enforcing check or workflow; add enforced_by or retire the rule"))
    for ekind, name in pairs:
        if ekind == "check":
            if not check_exists(name):
                out.append((ENFORCER_MISSING, f"rule '{rid}' names check '{name}', which does not exist; build it or fix the id"))
                continue
            paths = list(check_wired(name))
            if not paths:
                out.append((NOT_WIRED, f"rule '{rid}' check '{name}' exists but no workflow runs it; wire it into a workflow in .github/workflows/"))
            wired += paths
        else:
            problem = workflow_problem(name)
            if problem:
                out.append((ENFORCER_MISSING, f"rule '{rid}' names workflow '{name}', which {problem}; add it or fix the path"))
            else:
                wired.append(name)
    run, last = _text(rule.get("evidence_run")), parse_date(rule.get("last_run"))
    run_date = last
    if not RUN_URL.match(run) or last is None:
        out.append((NO_RUN, f"rule '{rid}' has no real run recorded; run the enforcement once and set evidence_run "
                            "(https://github.com/<owner>/<repo>/actions/runs/<id>) and last_run (YYYY-MM-DD, UTC)"))
    elif last > today:
        out.append((FUTURE_RUN, f"rule '{rid}' last_run {last} is in the future (today is {today} UTC); set the real run date"))
    else:
        age = (today - last).days
        limit = rule.get("max_age_days", default_max_age)
        if age > limit:
            out.append((STALE, f"rule '{rid}' last ran {age} days ago, the limit is {limit}; run it again and update last_run"))
        if verify_run is not None:
            problems = verify_run(rule, sorted(set(wired)))
            for p in problems or []:
                out.append((RUN_UNVERIFIED, f"rule '{rid}' evidence_run {p}"))
    decided_on = parse_date(rule.get("decided_on"))
    if decided_on and run_date and run_date < decided_on:
        out.append((RUN_BEFORE_DECISION, f"rule '{rid}' last ran on {run_date}, before it was decided on {decided_on}; run the enforcement after the decision"))
    if kind in ("url", "adr") and not URL.match(_text(rule.get("run_posted_at"))):
        out.append((RUN_NOT_POSTED, f"rule '{rid}' is decided at {value} but its run link is not posted there; "
                                    "post the evidence_run link in that issue, ADR or PR and set run_posted_at to that link"))
    posted_on = parse_date(rule.get("run_posted_on"))
    if decided_on and posted_on and posted_on < decided_on:
        out.append((RUN_BEFORE_DECISION, f"rule '{rid}' run link was posted on {posted_on}, before the decision on {decided_on}; post it after"))
    return out


def by_role(rules, **kw):
    """{role: [(rule id, flag, sentence)]} for flagged rules only."""
    out = {}
    for r in rules:
        for flag, sentence in flags(r, **kw):
            out.setdefault(r["role"], []).append((r["id"], flag, sentence))
    return out


def blocking(flagged):
    """True when any flagged item is more than a warning."""
    return any(f not in WARN_FLAGS for items in flagged.values() for _, f, _ in items)


def wired_workflows(check_id, check, workflows):
    """Workflow paths that run the check. workflows: {path: text}. A path counts when its text (comments dropped) holds the
    check id, or invokes `botvaerk_checks run` for an event the check handles (with no --only, or --only this id)."""
    out = []
    for path, text in sorted(workflows.items()):
        lines = re.sub(r"\\\n\s*", " ", text).splitlines()
        code = [l for l in lines if not l.lstrip().startswith("#")]
        if any(check_id in l for l in code):
            out.append(path)
            continue
        events, stage = getattr(check, "events", ()), getattr(check, "stage", None)
        for l in code:
            if not re.search(r"botvaerk_checks\s+(--\S+\s+\S+\s+)*run\b", l):
                continue
            ev, st, only = (re.search(rf"--{k}[ =](\S+)", l) for k in ("event", "stage", "only"))
            if only:
                continue  # --only a different id (the same id was matched above)
            if ev and ev.group(1).strip("\"'") in events and (not st or st.group(1).strip("\"'") == stage):
                out.append(path)
                break
    return out


def workflow_problem(path, read):
    """None when `path` is a workflow (.github/workflows/*.yml|yaml) or a CronJob manifest that exists; else why not. read(path) -> text|None."""
    text = read(path) if isinstance(path, str) else None
    if text is None:
        return "does not exist"
    if re.fullmatch(r"\.github/workflows/[^/]+\.ya?ml", path):
        return None
    if re.search(r"\.ya?ml$", path) and re.search(r"^kind:\s*CronJob\b", text, re.M):
        return None
    return "is neither a file under .github/workflows/ nor a CronJob manifest"
