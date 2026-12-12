"""Pure logic for `.botvaerk/rules.json`: the project's declared rules and why one is not alive.

A rule is alive when something enforces it, that thing exists, it really ran, the run is recent, and the
run link was posted where the rule was decided. No network, no clock of its own: the caller passes `today`.
Schema: toolkit/schema/rules.v1.json.
"""
import datetime
import re

from .. import roles, strict_json

PATH = ".botvaerk/rules.json"
DEFAULT_MAX_AGE_DAYS = 30
URL = re.compile(r"^https?://\S+$")
FIELDS = {"id", "role", "decision", "enforced_by", "evidence_run", "run_posted_at", "last_run", "max_age_days"}

NO_ENFORCEMENT = "no-enforcement"
ENFORCER_MISSING = "enforcer-missing"
NO_RUN = "no-run"
STALE = "stale-run"
RUN_NOT_POSTED = "run-not-posted"


class RulesError(ValueError):
    pass


def parse(text):
    """Return the rules list. Raises RulesError for unreadable JSON or a malformed rule."""
    try:
        data = strict_json.loads(text)
    except ValueError as e:
        raise RulesError(f"{PATH} is not valid JSON: {e}") from e
    rules = data.get("rules") if isinstance(data, dict) else None
    if not isinstance(rules, list):
        raise RulesError(f'{PATH} must be an object {{"rules": [...]}}')
    seen = set()
    for i, r in enumerate(rules):
        if not isinstance(r, dict) or not isinstance(r.get("id"), str) or not r["id"].strip():
            raise RulesError(f"{PATH}: rule #{i + 1} needs a text id")
        if r["id"] in seen:
            raise RulesError(f"{PATH}: duplicate rule id '{r['id']}'")
        seen.add(r["id"])
        unknown = sorted(set(r) - FIELDS)
        if unknown:
            raise RulesError(f"{PATH}: rule '{r['id']}' has unknown fields: {', '.join(unknown)}")
        if not isinstance(r.get("role"), str) or not r["role"].strip():
            raise RulesError(f"{PATH}: rule '{r['id']}' needs a role")
        if r["role"].strip() not in roles.ROLE_IDS:
            raise RulesError(f"{PATH}: rule '{r['id']}' has unknown role '{r['role']}'; use one of: {', '.join(sorted(roles.ROLE_IDS))}")
    return rules


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def enforcer(rule):
    """(kind, name) of what enforces the rule: ("check", id), ("workflow", path) or (None, None)."""
    by = rule.get("enforced_by")
    if isinstance(by, dict):
        for kind in ("check", "workflow"):
            if _text(by.get(kind)):
                return kind, by[kind].strip()
    return None, None


def _age_days(last_run, today):
    try:
        return (today - datetime.date.fromisoformat(last_run)).days
    except (TypeError, ValueError):
        return None


def flags(rule, check_exists, workflow_exists, today, default_max_age=DEFAULT_MAX_AGE_DAYS):
    """Return [(flag, sentence)] for one rule; empty means alive. Each sentence says how to fix."""
    rid, out = rule["id"], []
    kind, name = enforcer(rule)
    if kind is None:
        out.append((NO_ENFORCEMENT, f"rule '{rid}' has no enforcing check or workflow; add enforced_by or retire the rule"))
    elif kind == "check" and not check_exists(name):
        out.append((ENFORCER_MISSING, f"rule '{rid}' names check '{name}', which does not exist; build it or fix the id"))
    elif kind == "workflow" and not workflow_exists(name):
        out.append((ENFORCER_MISSING, f"rule '{rid}' names workflow '{name}', which does not exist; add it or fix the path"))
    run, last = _text(rule.get("evidence_run")), _text(rule.get("last_run"))
    if not URL.match(run) or _age_days(last, today) is None:
        out.append((NO_RUN, f"rule '{rid}' has no real run recorded; run the enforcement once and set evidence_run (link) and last_run (YYYY-MM-DD)"))
    else:
        limit = rule.get("max_age_days", default_max_age)
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
            limit = default_max_age
        age = _age_days(last, today)
        if age > limit:
            out.append((STALE, f"rule '{rid}' last ran {age} days ago, the limit is {limit}; run it again and update last_run"))
    if _text(rule.get("decision")) and not URL.match(_text(rule.get("run_posted_at"))):
        out.append((RUN_NOT_POSTED, f"rule '{rid}' is decided at {rule['decision'].strip()} but its run link is not posted there; "
                                    "post the evidence_run link in that issue, ADR or PR and set run_posted_at"))
    return out


def by_role(rules, **kw):
    """{role: [(rule id, flag, sentence)]} for flagged rules only."""
    out = {}
    for r in rules:
        for flag, sentence in flags(r, **kw):
            out.setdefault(r["role"].strip(), []).append((r["id"], flag, sentence))
    return out

