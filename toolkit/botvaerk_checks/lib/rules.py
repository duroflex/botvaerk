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


def check_report_only(value):
    """The params report_only. Returns a bool (default False), or raises RulesError for anything that is not a real bool."""
    if value is None:
        return False
    if not isinstance(value, bool):
        raise RulesError(f"params report_only must be true or false, got {value!r}")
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


def blocking_count(flagged):
    """How many flagged items are more than a warning (the ones that make the check FAIL)."""
    return sum(f not in WARN_FLAGS for items in flagged.values() for _, f, _ in items)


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
    """The workflow text uses something this reader will not guess at."""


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


_KEY = re.compile(r"""^("[^"]*"|'[^']*'|[^\s:'"\-#{\[&*!][^:]*?|-[^\s:][^:]*?)\s*:(?:\s+(.*))?$""")


_PLAIN_WORD = re.compile(r"[A-Za-z0-9_.-]+")


def _key(raw):
    """A mapping key. A quoted key must hold one plain word (letters, digits, `_`, `.`, `-`) and no backslash, so no escape or quote
    trick can spell a name the reader does not see (`"\\x69f"` is `if`). Anything else is refused."""
    raw = raw.strip()
    if raw[:1] in "'\"":
        if len(raw) < 3 or raw[-1] != raw[0] or "\\" in raw or not _PLAIN_WORD.fullmatch(raw[1:-1]):
            raise WorkflowError(f"quoted key that is not one plain word: {raw[:30]!r}")
        return raw[1:-1]
    if "\\" in raw or "\"" in raw or "'" in raw:
        raise WorkflowError(f"key with a quote or backslash: {raw[:30]!r}")
    return raw


_QUOTED = re.compile("'(?:[^']|'')*'|\"[^\"]*\"")


def _flow_closes(val):
    """True when the flow collection `val` closes its last bracket at its very end, outside every quoted string."""
    depth, i, node_start = 0, 0, True
    while i < len(val):
        ch = val[i]
        if node_start and ch in "'\"":
            m = _QUOTED.match(val, i)
            if not m or (ch == '"' and "\\" in m.group(0)):
                return False
            i, node_start = m.end(), False
            continue
        if ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
            if depth == 0:
                return i == len(val) - 1
        if not ch.isspace():
            node_start = ch in "[{,:"
        i += 1
    return False


def _scalar(val):
    """A plain, quoted or flow value on one line. Rejected: anchors, aliases, tags, a quote or bracket that does not close on
    its line (YAML would read the next lines as part of it), a nested `- ` or `? ` indicator, escapes in double quotes."""
    if val[:1] in "&*!%@`":
        raise WorkflowError(f"anchor, alias or tag: {val[:20]!r}")
    if val[:2] in ("- ", "? "):
        raise WorkflowError(f"nested indicator: {val[:20]!r}")
    if val[:1] in "[{" and not _flow_closes(val):
        raise WorkflowError("flow collection that does not close on its line")
    if val[:1] in "'\"":
        if val[0] == '"' and "\\" in val:
            raise WorkflowError("escape in a double-quoted scalar")
        if not _QUOTED.fullmatch(val):
            raise WorkflowError("quoted scalar that does not close on its line")
        return val[1:-1]
    return val


def load_workflow(text):
    """Parse workflow text into nested dicts, lists and strings. Raises WorkflowError for several documents, tab indentation,
    a duplicate key, an anchor, alias or tag, an escape in a double-quoted scalar, a scalar that continues on the next line,
    or any line it cannot place. Block scalars (`|`, `>`) keep their lines, joined by newlines. Flow style (`[a]`, `{a: b}`)
    comes back as the raw string, which no consumer treats as a list or map."""
    raw = []
    started = False
    for l in text.splitlines():
        if re.match(r"[ \t]*\t", l) and l.strip():
            raise WorkflowError("tab indentation")
        s = _strip_comment(l)
        if re.fullmatch(r"(---|\.\.\.)(\s.*)?", s):
            if started or s.startswith("..."):
                raise WorkflowError("more than one YAML document")
            started = True
            s = ""
        elif s.strip():
            if s.startswith("%"):
                raise WorkflowError("directive")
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

    def no_continuation(ind):
        if more() and indent(raw[pos]) > ind:
            raise WorkflowError("scalar continues on the next line")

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
                out.append(_scalar(rest.strip()))
                pos += 1
                no_continuation(ind)
        return out

    def mapping(ind):
        nonlocal pos
        out = {}
        while more() and indent(raw[pos]) == ind and not raw[pos].lstrip().startswith("- "):
            m = _KEY.match(raw[pos].strip())
            pos += 1
            if not m:
                raise WorkflowError(f"line is not a key: {raw[pos - 1].strip()[:30]!r}")
            key, val = _key(m.group(1)), (m.group(2) or "").strip()
            if key in out:
                raise WorkflowError(f"duplicate key {key!r}")
            if key == "<<":
                raise WorkflowError("merge key")
            if val[:1] in ("|", ">"):
                body = []
                while pos < len(raw) and (not raw[pos].strip() or indent(raw[pos]) > ind):
                    body.append(raw[pos].strip())
                    pos += 1
                out[key] = "\n".join(b for b in body if b)
            elif val == "":
                if more() and indent(raw[pos]) == ind and raw[pos].lstrip().startswith("- "):
                    out[key] = seq(ind)
                else:
                    out[key] = block(ind + 1)
            else:
                out[key] = _scalar(val)
                no_continuation(ind)
        return out

    result = block(0)
    if more():
        raise WorkflowError("text the reader could not place")
    return result if result is not None else {}


def _id_tokens(value):
    return [t for t in re.split(r"[\s,\[\]{}\"']+", value) if t] if isinstance(value, str) else []


# ---- what counts as wired: two structured forms only, everything else is not wired.

STRICT_TRIGGERS = {"pr": {"pull_request", "pull_request_target", "merge_group", "workflow_call"},
                   "weekly": {"schedule", "workflow_dispatch", "workflow_call"}}
# The old file name `toolkit-pr.yml` (renamed in 0.14.0, #386) counts for one release, 0.15.x: a re-pin PR is judged by the new
# engine against the base commit's still-old caller. Drop `(?:reusable-)?` back to `reusable-` at 0.16.0 (#393; a test fails then).
_REUSABLE = re.compile(r"^([A-Za-z0-9_.-]+)/botvaerk/\.github/workflows/(?:reusable-)?toolkit-pr\.yml@([0-9a-f]{40})$")
_SHA = re.compile(r"^[0-9a-f]{40}$")
_REUSABLE_INPUTS = {"toolkit_ref", "event"}  # the inputs reusable-toolkit-pr.yml declares; it has no `only`
_LOCAL_REUSABLE = "./.github/workflows/reusable-toolkit-pr.yml"
_PYTHON_FLAGS = {"-I", "-P", "-B", "-u"}
_FLAGS = {"--event", "--only", "--stage", "--context", "--repo", "--pr", "--base", "--body-file", "--trusted-root",
          "--data-root", "--format"}
_ENV_BLOCKED = re.compile(r"^(PATH|ENV|BASH_ENV|SHELLOPTS|PS4|IFS|GH_HOST|LD_[A-Z_]*|PYTHON[A-Z_]*)$", re.I)
_TRUSTED_VAR = re.compile(r"^\$RUNNER_TEMP(?:/[A-Za-z0-9_.-]+)*$")
_TRUSTED_ABS = re.compile(r"^/[A-Za-z0-9_./:@+,=-]+$")
_WORKSPACE = re.compile(r"^/(?:home/runner/work/[^/]+/[^/]+|github/workspace)/?$")
_VALUE = re.compile(r"(?:\$[A-Za-z_][A-Za-z0-9_]*)?[A-Za-z0-9_./:@+=,-]*")  # at most one variable reference, at the start
_ASSIGN = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=([A-Za-z0-9_./:@+,-]*)$")


def _value(tok, allow_var):
    """A flag value: literal safe characters, or (allow_var) `"$NAME"`/`"$NAME/x"` as one word in double quotes. A `$VAR` must be
    double-quoted and a quoted word must hold a `$VAR`. None when it is anything else."""
    quoted = len(tok) > 1 and tok[0] == tok[-1] == '"'
    inner = tok[1:-1] if quoted else tok
    if not inner or inner[0] == "-" or not _VALUE.fullmatch(inner) or ("$" in inner) != quoted or (quoted and not allow_var):
        return None
    return inner


def _trusted_root_ok(v):
    """--trusted-root must be an absolute path or `$RUNNER_TEMP` (optionally with plain sub-folders). Never `.`, a relative path,
    `$GITHUB_WORKSPACE`, a `..` path, the head, or the workspace itself (`/home/runner/work/<r>/<r>`, `/github/workspace`)."""
    if re.search(r"(^|/)(\.\.|head)(/|$)", v, re.I):
        return False
    return bool(_TRUSTED_VAR.match(v) or (_TRUSTED_ABS.match(v) and not _WORKSPACE.match(v)))


def _env_ok(node):
    """No `env:` map, or one that sets none of PATH, BASH_ENV, PYTHON*, LD_*, GH_HOST ... (an `env:` that is not a map: not ok)."""
    if not isinstance(node, dict) or "env" not in node:
        return True
    env = node["env"]
    return isinstance(env, dict) and not any(_ENV_BLOCKED.match(str(k)) for k in env)


def command_event(run, check_id, check):
    """The event a step `run:` runs the check for, or None. The run must be ONE line of exactly the form
    `[env] [VAR=x ...] python3 [-I|-P|-B|-u] -m botvaerk_checks run --event E --only <id> [known flags]`: words split on single
    spaces, only safe characters, no shell operator, quote (except one pair around a `$VAR` value), backslash, glob, `--help`,
    `--fixture`, a repeated `--event` or `--only`, or an event the check does not handle. Required: `-P` or `-I` on python,
    `--context github`, and `--trusted-root` (see `_trusted_root_ok`)."""
    if not isinstance(run, str):
        return None
    lines = [l for l in run.split("\n") if l.strip()]
    if len(lines) != 1 or re.search(r"[^\x20-\x7e]", lines[0]) or "  " in lines[0].strip():
        return None
    words = lines[0].strip().split(" ")
    i = 1 if words[0] == "env" else 0
    while i < len(words):
        m = _ASSIGN.match(words[i])
        if not m:
            break
        if _ENV_BLOCKED.match(m.group(1)):
            return None
        i += 1
    if words[i:i + 1] not in (["python3"], ["python"]):
        return None
    i += 1
    pyflags = set()
    while i < len(words) and words[i] in _PYTHON_FLAGS:
        pyflags.add(words[i])
        i += 1
    if not pyflags & {"-P", "-I"}:
        return None
    if words[i:i + 3] != ["-m", "botvaerk_checks", "run"]:
        return None
    args = words[i + 3:]
    opts = {}
    j = 0
    while j < len(args):
        flag = args[j]
        if flag not in _FLAGS or flag in opts or j + 1 >= len(args):
            return None  # unknown flag (--help, --fixture, positionals, --only=x), repeated flag, or no value
        literal_only = flag in ("--event", "--only", "--stage", "--context", "--format")
        val = _value(args[j + 1], allow_var=not literal_only)
        if val is None:
            return None
        opts[flag] = val
        j += 2
    event, only = opts.get("--event"), opts.get("--only")
    if only != check_id or not event or opts.get("--context") != "github":
        return None
    if not _trusted_root_ok(opts.get("--trusted-root", "")):
        return None  # missing, relative, the workspace or the PR head: the head is data, never the trusted side
    if check is not None and event not in getattr(check, "events", ()):
        return None
    return event


def _truthy_if(node):
    """`if:` absent, or exactly `true`. An expression (`${{ ... }}`, `always()`, `a == b`) is not statically true."""
    return "if" not in node or (isinstance(node["if"], str) and node["if"].strip() == "true")


def _triggers(on):
    if isinstance(on, dict):
        return {str(k) for k in on}
    return set(_id_tokens(on))


def _trigger_ok(event, triggers):
    return bool(STRICT_TRIGGERS.get(event, set()) & triggers) if event in STRICT_TRIGGERS else bool(triggers)


def _has_shell(node):
    """`defaults.run.shell` (or a `defaults` this reader cannot read) on a workflow or job: the shell is not the default one."""
    d = node.get("defaults")
    if d is None:
        return False
    run = d.get("run") if isinstance(d, dict) else d
    return not isinstance(d, dict) or (run is not None and (not isinstance(run, dict) or "shell" in run))


def _reusable_event(job, check_id, check, repo):
    """The event when the job `uses:` the toolkit-pr workflow of this repo's owner pinned by 40-hex sha (or the local copy when the repo
    is botvaerk itself), `with.toolkit_ref` is the same sha (any 40-hex sha for the local copy; duroflex/botvaerk may also leave it out
    on the local copy), and `with` holds only toolkit_ref and
    event (reusable-toolkit-pr.yml has no `only` input, so the workflow runs every check of the event). Else None."""
    uses = job.get("uses")
    local_bare = uses == _LOCAL_REUSABLE and (repo or "").lower() == "duroflex/botvaerk"
    with_ = job.get("with", {} if local_bare else None)
    if not isinstance(uses, str) or not isinstance(with_, dict) or set(with_) - _REUSABLE_INPUTS:
        return None
    owner, _, name = (repo or "").partition("/")
    m = _REUSABLE.match(uses)
    ref = with_.get("toolkit_ref")
    if local_bare and "toolkit_ref" not in with_:
        pass  # botvaerk calling its own copy: the workflow takes the engine of the base commit
    elif m and owner and m.group(1).lower() == owner.lower():
        if ref != m.group(2):
            return None
    elif uses == _LOCAL_REUSABLE and name.lower() == "botvaerk":
        if not (isinstance(ref, str) and _SHA.match(ref)):
            return None
    else:
        return None
    event = with_.get("event", "pr")
    if not isinstance(event, str) or "$" in event or "{" in event or (check is not None and event not in getattr(check, "events", ())):
        return None
    return event


def _job_event(job, check_id, check, repo, shell_off):
    if not isinstance(job, dict) or not _truthy_if(job) or "continue-on-error" in job or shell_off or _has_shell(job) or not _env_ok(job):
        return None
    if "uses" in job:
        return _reusable_event(job, check_id, check, repo)
    steps = job.get("steps")
    for step in steps if isinstance(steps, list) else []:
        if not isinstance(step, dict) or not _truthy_if(step) or "continue-on-error" in step or "shell" in step or not _env_ok(step):
            continue
        timeout = step.get("timeout-minutes")
        if timeout is not None and not (isinstance(timeout, str) and timeout.isdigit() and int(timeout) > 0):
            continue
        event = command_event(step.get("run"), check_id, check)
        if event is not None:
            return event
    return None


def wired_workflows(check_id, check, workflows, repo=None):
    """Workflow paths that really run the check. workflows: {path: text}; repo: "owner/name" of the project (None: unknown, so no
    reusable-workflow form counts). A workflow is wired for a check only through one of two structured forms:
    1. a job that `uses:` exactly `<owner of repo>/botvaerk/.github/workflows/reusable-toolkit-pr.yml@<40-hex sha>` (or the local file when the
       repo is botvaerk itself; a toolkit-v* tag is mutable and not accepted), `with.toolkit_ref` the same sha, `with.event` an event the
       check handles (default pr); duroflex/botvaerk may leave toolkit_ref out on the local file; `with` may hold nothing else (the workflow has no `only` input), so it runs every check of the event;
    2. a step whose `run:` is the one line `python3 -P -m botvaerk_checks run --event E --only <id> --context github --trusted-root R`
       (see `command_event`).
    Either way the job and step have no `if` (or exactly `true`), no `continue-on-error`, no `shell`/`defaults.run.shell`, no `env:`
    (workflow, job or step) setting PATH, BASH_ENV, PYTHON*, LD_* or GH_HOST, and the
    workflow has a trigger that runs the event (pull_request, pull_request_target, merge_group or workflow_call for `pr`;
    schedule, workflow_dispatch or workflow_call for `weekly`). The text is read by `load_workflow`, which refuses what it cannot
    judge. Everything else is not wired."""
    out = []
    check = check if hasattr(check, "events") else None  # no events known: any trigger will do
    for path, text in sorted(workflows.items()):
        try:
            tree = load_workflow(text)
        except (RecursionError, IndexError, ValueError):
            continue
        if not isinstance(tree, dict) or not isinstance(tree.get("jobs"), dict):
            continue
        if not _env_ok(tree):
            continue
        triggers, shell_off = _triggers(tree.get("on")), _has_shell(tree)
        for job in tree["jobs"].values():
            event = _job_event(job, check_id, check, repo, shell_off)
            if event is not None and _trigger_ok(event, triggers):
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
