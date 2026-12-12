"""Pure logic for `.botvaerk/rules.json`: the project's declared rules and why one is not alive.

A rule is alive when it was decided somewhere real, something enforces it, that thing exists and is wired into a
workflow, it really ran (a real Actions run link), the run is recent, and the run link was posted where the
decision was made. No network and no clock of its own: the caller passes `today` (a UTC date) and the callbacks
that look at files and runs. Schema: toolkit/schema/rules.v1.json.
"""
import datetime
import re
import shlex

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
          verify_run=None, adr_exists=None, verify_posted=None):
    """Return [(flag, sentence)] for one rule; empty means alive. Each sentence says how to fix.

    check_exists(id) -> bool; check_wired(id) -> list of workflow paths that invoke it; workflow_problem(path) -> None or
    why the path is no workflow; verify_run(rule, workflow_paths) -> list of problems, or None when offline;
    adr_exists(path) -> bool (None = not checked); verify_posted(rule) -> list of problems with where the run link was posted
    (None = offline: only the link syntax is checked)."""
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
    if kind in ("url", "adr"):
        posted = _text(rule.get("run_posted_at"))
        if not URL.match(posted):
            out.append((RUN_NOT_POSTED, f"rule '{rid}' is decided at {value} but its run link is not posted there; "
                                        "post the evidence_run link in that issue, ADR or PR and set run_posted_at to that link"))
        else:
            problems = verify_posted(rule) if verify_posted is not None else (
                [] if posted_ref(posted) else ["is not a link to an issue, PR or ADR on GitHub"])
            for p in problems:
                out.append((RUN_NOT_POSTED, f"rule '{rid}' run_posted_at {p}"))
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


POSTED_THREAD = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/(?:issues|pull)/([0-9]+)(?:#issuecomment-[0-9]+)?/?$")
POSTED_ADR = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/blob/[^/\s]+/((?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.md)(?:#\S*)?$")


def posted_ref(url):
    """('thread', 'owner/repo', number) for an issue or PR link (a comment anchor is allowed), ('adr', 'owner/repo', path) for a
    markdown file link, else None."""
    url = url.strip() if isinstance(url, str) else ""
    m = POSTED_THREAD.match(url)
    if m:
        return "thread", m.group(1), int(m.group(2))
    m = POSTED_ADR.match(url)
    return ("adr", m.group(1), m.group(2)) if m else None


def run_base_url(url):
    m = RUN_URL.match(url.strip())
    return f"https://github.com/{m.group(1)}/{m.group(2)}/actions/runs/{m.group(3)}" if m else None


def mentions_run(text, url):
    base = run_base_url(url)
    return bool(base and re.search(re.escape(base) + r"(?![0-9])", text or "", re.I))


def mentions_ref(text, ref):
    """True when `text` links to the thread or file `ref` (a posted_ref tuple); #N counts for a thread of the same repo."""
    kind, repo, what = ref
    if kind == "thread":
        pat = rf"github\.com/{re.escape(repo)}/(?:issues|pull)/{what}(?![0-9])|(?<![\w/&]){'#'}{what}(?![0-9])"
    else:
        pat = rf"github\.com/{re.escape(repo)}/blob/[^/\s]+/{re.escape(what)}(?![\w.-])|(?<![\w./-]){re.escape(what)}(?![\w.-])"
    return bool(re.search(pat, text or "", re.I))


# ---- reading workflow files: a small, strict YAML subset (comments dropped, nested maps and lists, block scalars).
# Anything it is unsure of is rejected (WorkflowError) so the workflow counts as not wired: fail closed.

class WorkflowError(ValueError):
    """The workflow text uses something this reader will not guess at (several documents, tabs, duplicate keys)."""


def _strip_comment(line):
    quote = None
    for i, ch in enumerate(line):
        if quote:
            quote = None if ch == quote else quote
        elif ch in "'\"" and (i == 0 or line[i - 1] in " \t:-,[{"):
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1].isspace()):
            return line[:i].rstrip()
    return line.rstrip()


_KEY = re.compile(r"""^("[^"]*"|'[^']*'|[^\s:'"\-#{\[][^:]*?|-[^\s:][^:]*?)\s*:(?:\s+(.*))?$""")


def load_workflow(text):
    """Parse workflow text into nested dicts, lists and strings. Raises WorkflowError for several documents, tab indentation
    or a duplicate key; anything else it cannot read is skipped, never guessed."""
    joined = re.sub(r"\\[ \t]*\n[ \t]*", " ", text)
    raw = []
    started = False
    for l in joined.splitlines():
        if re.match(r"[ \t]*\t", l) and l.strip():
            raise WorkflowError("tab indentation")
        s = _strip_comment(l)
        if re.fullmatch(r"(---|\.\.\.)(\s.*)?", s):
            if started or s.startswith("..."):
                raise WorkflowError("more than one YAML document")
            started = True
            s = ""
        elif s.strip():
            started = True
        raw.append(s)
    pos = 0

    def indent(l):
        return len(l) - len(l.lstrip())

    def more():
        nonlocal pos
        while pos < len(raw) and not raw[pos].strip():
            pos += 1
        return pos < len(raw)

    def block(min_indent):
        if not more() or indent(raw[pos]) < min_indent:
            return None
        ind = indent(raw[pos])
        return seq(ind) if raw[pos].lstrip().startswith("- ") or raw[pos].strip() == "-" else mapping(ind)

    def seq(ind):
        nonlocal pos
        out = []
        while more() and indent(raw[pos]) == ind and (raw[pos].lstrip().startswith("- ") or raw[pos].strip() == "-"):
            rest = raw[pos].lstrip()[1:]
            if not rest.strip():
                pos += 1
                out.append(block(ind + 1))
            elif _KEY.match(rest.strip()):
                raw[pos] = " " * (ind + 1) + rest
                out.append(block(ind + 1))
            else:
                out.append(rest.strip())
                pos += 1
        return out

    def mapping(ind):
        nonlocal pos
        out = {}
        while more() and indent(raw[pos]) == ind and not raw[pos].lstrip().startswith("- "):
            m = _KEY.match(raw[pos].strip())
            pos += 1
            if not m:
                continue
            key, val = m.group(1).strip("'\""), (m.group(2) or "").strip()
            if key in out:
                raise WorkflowError(f"duplicate key {key!r}")
            if val[:1] in ("|", ">"):
                body = []
                while pos < len(raw) and (not raw[pos].strip() or indent(raw[pos]) > ind):
                    body.append(raw[pos].strip())
                    pos += 1
                out[key] = (" " if val[0] == ">" else "\n").join(b for b in body if b or val[0] == "|")
            elif val == "":
                if more() and indent(raw[pos]) == ind and raw[pos].lstrip().startswith("- "):
                    out[key] = seq(ind)
                else:
                    out[key] = block(ind + 1)
            else:
                out[key] = val[1:-1] if len(val) > 1 and val[0] == val[-1] and val[0] in "'\"" else val
        return out

    result = block(0)
    return result if result is not None else {}


def _id_tokens(value):
    return [t for t in re.split(r"[\s,\[\]{}\"']+", value) if t] if isinstance(value, str) else []


# ---- reading one `run:` script: the toolkit must be the command that runs, not text, not skipped, not allowed to fail

_PUNCT = set("();<>|&")
_PRELUDE = {"cd", "export", "set", "pushd", "popd", "unset"}
_COMPOUND = {"if", "while", "until", "for", "case", "select", "function", "then", "do", "else", "elif", "{", "}", "fi", "done", "esac"}
_PYTHON = re.compile(r"(?:.*/)?python[0-9.]*$")


def _tokens(line):
    """Shell words of one line, operators as separate tokens; None when the quoting does not close (fail closed)."""
    lex = shlex.shlex(line, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    lex.commenters = "#"
    try:
        return list(lex)
    except ValueError:
        return None


def _is_punct(tok):
    return bool(tok) and all(c in _PUNCT for c in tok)


def _last_option(args, name):
    """Value of the last `--name v` / `--name=v` (argparse keeps the last one); '' when given without a value; None when absent."""
    found = None
    for i, t in enumerate(args):
        if t == name:
            found = args[i + 1] if i + 1 < len(args) else ""
        elif t.startswith(name + "="):
            found = t[len(name) + 1:]
    return found


def _runner_args(words):
    """Arguments after `python -m botvaerk_checks` / `botvaerk_checks` when `words` start that way (after VAR=x or env), else None."""
    i = 0
    if words[:1] == ["env"]:
        i = 1
    while i < len(words) and re.match(r"[A-Za-z_][A-Za-z0-9_]*=", words[i]):
        i += 1
    if i >= len(words):
        return None
    exe = words[i]
    if _PYTHON.match(exe):
        i += 1
        while i < len(words) and re.fullmatch(r"-[A-Za-z]+", words[i]) and words[i] != "-m":
            i += 1
        if words[i:i + 2] == ["-m", "botvaerk_checks"]:
            return words[i + 2:]
        return None
    return words[i + 1:] if exe == "botvaerk_checks" or exe.endswith("/botvaerk_checks") else None


def _line_wires(words, check_id, check):
    """Events the command on this line runs the check for (a frozenset, or None when it is not the check), or False."""
    args = _runner_args(words)
    if args is None:
        return None
    rest, i = [], 0
    while i < len(args):  # global options (--project-checks X) come before the subcommand
        if args[i] == "--project-checks":
            i += 2
        elif args[i].startswith("--project-checks="):
            i += 1
        else:
            break
    if i >= len(args) or args[i] != "run":
        return None  # doctor, list, explain ... never run the checks
    rest = args[i + 1:]
    event, stage, only = (_last_option(rest, n) for n in ("--event", "--stage", "--only"))
    if not event:
        return None  # argparse requires --event
    events = getattr(check, "events", None)
    if only is not None:
        if only != check_id:
            return None
    elif check is None or (stage is not None and "$" not in stage and stage != getattr(check, "stage", None)) or (stage == ""):
        return None
    if "$" in event:
        return frozenset(events) if events is not None else frozenset({"?"})
    if check is not None and event not in events:
        return None
    return frozenset({event})


def _script_events(script, check_id, check):
    """Events for which `script` runs the check as the leading command of a line (after `env VAR=x`, `cd x &&`...), else None."""
    term = None
    for line in script.splitlines():
        if term is not None:
            term = None if line.strip() == term else term
            continue
        if not line.strip():
            continue
        toks = _tokens(line)
        if toks is None:
            return None  # quoting does not close: what follows may be inside a string
        for j, t in enumerate(toks):
            if t in ("<<", "<<-") and j + 1 < len(toks):
                term = toks[j + 1].lstrip("-")
        if toks and (toks[0] in _COMPOUND or toks[0] in ("exit", "return") or "()" in toks[0]):
            return None  # control flow or an early exit: later lines may never run
        if any(t in ("||", "&", "(", ")") for t in toks):
            continue  # may be skipped or allowed to fail (`true || x`, `x || true`), or run in a subshell
        segs, cur = [], []
        for t in toks:
            if t in ("&&", ";"):
                segs.append(cur)
                cur = []
            elif _is_punct(t):
                break  # pipe or redirect: the rest is not arguments of the command
            else:
                cur.append(t)
        segs.append(cur)
        for k, seg in enumerate(segs):
            if k < len(segs) - 1:
                if not seg or (seg[0] not in _PRELUDE and not re.match(r"[A-Za-z_][A-Za-z0-9_]*=", seg[0])):
                    break
                continue
            ev = _line_wires(seg, check_id, check) if seg else None
            if ev is not None:
                return ev
    return None


# ---- jobs, steps, triggers

STRICT_TRIGGERS = {"pr": {"pull_request", "pull_request_target", "merge_group", "workflow_call"},
                   "weekly": {"schedule", "workflow_dispatch", "workflow_call"}}
_FALSE_WORDS = {"false", "0", "no", "off", "null", "", "!true", "!1"}


def _bare(expr):
    return re.sub(r"[\s${}()]", "", expr).strip("'\"").lower()


def _falsy(value):
    """True when an `if:` can only be false: a false literal, or an `&&` chain holding one (`false && true`)."""
    if not isinstance(value, str):
        return False
    inner = re.sub(r"^\s*\$\{\{|\}\}\s*$", "", value.strip())
    return all(any(_bare(op) in _FALSE_WORDS for op in alt.split("&&")) for alt in inner.split("||"))


def _tolerates_failure(node):
    """continue-on-error set to anything but a false literal: a failure of this step or job does not block."""
    v = node.get("continue-on-error")
    return v is not None and _bare(str(v)) not in ("false", "0", "no", "off")


def _disabled(node):
    return _falsy(node.get("if")) or _tolerates_failure(node)


def _triggers(on):
    if isinstance(on, dict):
        return {str(k) for k in on}
    if isinstance(on, list):
        return {str(t) for t in on}
    return set(_id_tokens(on))


def _trigger_ok(events, check, triggers):
    if not triggers:
        return False
    if check is None or events is None:
        return True
    for e in events:
        if e in getattr(check, "events", ()) or e == "?":
            if e not in STRICT_TRIGGERS or STRICT_TRIGGERS[e] & triggers:
                return True
    return False


def _job_wires(job, check_id, check, triggers):
    if not isinstance(job, dict) or _disabled(job):
        return False
    uses, with_ = job.get("uses"), job.get("with")
    if isinstance(uses, str) and re.search(r"/toolkit-[\w-]+\.ya?ml(@|$)", uses):
        params = with_ if isinstance(with_, dict) else {}
        named = [t for k in ("only", "checks") for t in _id_tokens(params.get(k))]
        event = str(params.get("event") or "pr").strip("\"'")
        events = getattr(check, "events", None)
        selected = check_id in named if named else check is not None
        return selected and (check is None or event in events) and _trigger_ok({event}, check, triggers)
    steps = job.get("steps")
    for step in steps if isinstance(steps, list) else []:
        if isinstance(step, dict) and not _disabled(step) and isinstance(step.get("run"), str):
            ev = _script_events(step["run"], check_id, check)
            if ev is not None and _trigger_ok(ev, check, triggers):
                return True
    return False


def wired_workflows(check_id, check, workflows):
    """Workflow paths that really run the check. workflows: {path: text}. The text is parsed strictly (several documents, tab
    indentation, duplicate keys: not wired). A path counts when, in `jobs.<job>.steps[].run` of a job and step that are not
    disabled (`if` false, e.g. `false && x`) and not allowed to fail (`continue-on-error`), a line is `botvaerk_checks run
    --event E` as its leading command (after `env VAR=x`, `cd x &&`), with `--only <id>` (the last one wins) or, without --only,
    an event and stage the check handles; or the job `uses:` the reusable toolkit workflow for such an event; and the workflow
    is triggered by something that can run that event (pull_request or workflow_call for `pr`; schedule or workflow_dispatch
    for `weekly`). Echo, comments, heredocs, `||`, an earlier `exit`, `doctor`, names and env values never count."""
    out = []
    check = check if hasattr(check, "events") else None  # no events known: any trigger will do
    for path, text in sorted(workflows.items()):
        try:
            tree = load_workflow(text)
        except (RecursionError, IndexError, ValueError):
            continue
        if not isinstance(tree, dict) or not isinstance(tree.get("jobs"), dict):
            continue
        triggers = _triggers(tree.get("on"))
        if any(_job_wires(job, check_id, check, triggers) for job in tree["jobs"].values()):
            out.append(path)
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
