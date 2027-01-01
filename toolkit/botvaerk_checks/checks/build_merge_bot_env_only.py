"""Only the merge bot's own jobs may use the environment that holds the push App key (ADR 0889, #370).

A PR fails when it adds or changes a job that, unless `allowed_files` lists that job of that file, names the environment
(`environment:` string or mapping `name:`, any case), has an expression or otherwise non-literal environment (it could resolve
to it), or passes it on as `with.push_environment` to a reusable workflow. Every added or changed job, listed or not, also fails
when its job-level `uses:` is neither a `./.github/workflows/<file>` path nor allowed by `allowed_reusables`: a called workflow
from elsewhere (or from another ref of this repository) can declare the environment itself. Workflows are read from the PR head;
a changed workflow the strict reader cannot parse fails (anchors, tags, multi-line quotes or flow collections, several documents,
no `jobs` mapping). A workflow is refused when it has a line break other than LF or CRLF, or a mapping with two keys
that differ only by case or surrounding space (the entries of an `env` map aside). A job whose text, and the workflow's `env` and `defaults`, are the same on the trusted base is not judged;
without a base copy it is.
An allowed job is judged by its shape. One that calls a reusable workflow (`uses:`) may hold only the keys of such a call, pass
secrets by name (no `inherit`), keep `with.toolkit_ref` when the base job has it and, when it has one, set it to the sha its `uses:` is pinned to (`main` for a local
path), so a re-pin changes both together. In one that runs steps itself, these fail against the base copy of the job: a new
remote step (`uses:` of an action the base job does not use that often, or a new ref that is not a 40 hex sha; a sha bump passes)
and a new or changed `run:` step that uses a secret (`secrets` or `github.token` in the step, or in the job's or workflow's `env`);
a `with:` of an actions/checkout step that is added, removed or changed; and a new, changed or moved step ahead of a `run:` step
that uses a secret (for both, a new 40 hex sha alone is no change).
Without a base copy every remote step and secret `run:` step is new. Everything else in that job is not judged. In a file named in `allowed_files`, a
trigger (`on`) that the base copy does not have fails; without a base copy only the triggers in SAFE_TRIGGERS are allowed.
Params (trusted config only): `allowed_files` (list of `{"file": <workflow path>, "jobs": [<job id>, ...]}`; unset = the check
SKIPs, `[]` = no job is allowed), `allowed_reusables` (default none) and `environment` (default "merge-bot"). An entry of
`allowed_reusables` is an exact `owner/repo/path@<40 hex sha>`, or, only for the toolkit's own reusables, the path without `@`:
`uses:` may then pin any commit that the API confirms is on the toolkit's `main`, and `with.toolkit_ref`, when set, must be that
commit, so a re-pin needs no config change.
A changed toolkit pin must be on the toolkit's `main` and not older than the one it replaces; only the PR's own change counts.
A toolkit pin in a changed workflow (a job's `uses:` or `with.toolkit_ref` with a 40 hex sha, or the `ref` of a checkout
step of the toolkit), in any job, is changed when it differs from the pin in the same place in the file as it was where the
branch started (the PR's patch applied backwards; without a patch that fits, the base copy). A checkout step is the same place by
its `with.path`, then its `name`, then its position. A changed sha must be confirmed to be on `main`, and fails when it is a
strict ancestor of the pin in the same place on the base copy (without one there, the start copy) or the API cannot compare them.
A branch, tag, expression or missing ref in place of a sha fails too. A place without a pin in either copy is compared with all
pins of that reusable (or of checkouts) in the job, else in the file, and may repeat one. A changed toolkit checkout must write
its `with` in block form. Runs on the `pr` event; the merge bot also runs it itself before it lands a protected-path PR
(botvaerk_merge_bot.env_only_failures), so a PR cannot drop it by editing its own CI job.
"""
import re
from collections import Counter, namedtuple

from ..api import Result, Status
from ..lib import rules

WORKFLOW = re.compile(r"\.github/workflows/[^/]+\.ya?ml\Z")
DEFAULT_ENVIRONMENT = "merge-bot"
LOCAL_REUSABLE = re.compile(r"\./\.github/workflows/[^/@]+\.ya?ml")
PINNED_REUSABLE = re.compile(r"[\w.-]+/[\w.-]+/[^@\s]+@[0-9a-f]{40}")
TOOLKIT_REPO, TOOLKIT_BRANCH = "duroflex/botvaerk", "main"   # fixed: no param can widen the path-only entries
TOOLKIT_REUSABLE = re.compile(re.escape(TOOLKIT_REPO) + r"/\.github/workflows/[\w.-]+\.ya?ml")
EXPRESSION = re.compile(r"""\$\{\{((?:'[^']*'|[^'}]|\}(?!\}))*)\}\}""")
# inside ${{ }}: the `secrets` context in any form, or `github` not followed by one literal property other than `token`
EXPRESSION_SECRET = re.compile(r"""\bsecrets\b|\bgithub\b(?!\s*(?:\.\s*(?!token\b)[a-z_]|\[\s*'(?!token')[\w-]+'\s*\]))""", re.I)
CALL_KEYS = {"name", "if", "needs", "permissions", "concurrency", "uses", "with", "secrets"}   # a job that calls a reusable workflow
SHA = re.compile(r"[0-9a-f]{40}")
HUNK = re.compile(r"@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
Pin = namedtuple("Pin", "job place what path name value")
SECRET_USE = re.compile(r"\bsecrets\s*[.\[]|\(\s*secrets\s*\)|\bgithub\s*(\.\s*token\b|\[\s*'token')", re.I)
# line breaks to `str.splitlines` other than LF and CRLF
OTHER_BREAK = re.compile("[\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029]|\r(?!\n)")
SAFE_TRIGGERS = {"workflow_run", "workflow_dispatch", "schedule", "workflow_call"}   # none of them runs a PR's copy of the file


def _lower(mapping):
    """(lower-cased key, value) pairs: two keys that differ only by case are both judged."""
    return [(str(k).strip().lower(), v) for k, v in mapping.items()]


def _not_allowed(value, environment):
    """Why this environment name is not provably another one, or None."""
    if not isinstance(value, str) or value[:1] in ("[", "{") or not value.strip():
        return "is not a plain name (write it as a literal, in block form)"
    if "${{" in value:
        return f"is an expression ({value}), which could resolve to {environment}"
    if value.strip().casefold() == environment.casefold():
        return f"is {value.strip()}"
    return None


def _toolkit_pin(value, reusables):
    """The sha of a `uses:` value that a path-only (toolkit) entry covers, else None."""
    path, _, ref = value.partition("@") if isinstance(value, str) else ("", "", "")
    return ref if path in reusables and SHA.fullmatch(ref) else None


def uses_problems(job, reusables, on_main=lambda sha: None):
    """A job-level `uses:` must be a local workflow path, an exactly listed pinned one, or a listed toolkit path pinned to a
    commit for which `on_main` answers True (None = unknown, which fails)."""
    out = []
    for key, value in _lower(job):
        if key != "uses" or (isinstance(value, str) and (LOCAL_REUSABLE.fullmatch(value) or value in reusables)):
            continue
        sha = _toolkit_pin(value, reusables)
        if sha is None:
            out.append(f"uses {value}, which is neither a ./.github/workflows/ path nor allowed by params allowed_reusables")
        elif on_main(sha) is not True:
            out.append(f"uses {value}, whose commit is not confirmed to be on {TOOLKIT_BRANCH} of {TOOLKIT_REPO}")
    return out


def environment_problems(job, environment):
    out = []
    for key, value in _lower(job):
        if key == "environment":
            names = [v for k, v in _lower(value) if k == "name"] if isinstance(value, dict) else [value]
            for name in names or [None]:
                why = _not_allowed(name, environment)
                if why:
                    out.append(f"environment {why}")
        elif key == "with":
            if not isinstance(value, dict):
                out.append("`with` is not a block mapping, so it cannot be judged")
                continue
            for k, v in _lower(value):
                if k == "push_environment" and v not in ("", None):
                    why = _not_allowed(v, environment)
                    if why:
                        out.append(f"with.push_environment {why}")
    return out


def _steps(job):
    """The parsed steps of a job ([] without any), or None when `steps` is not a block list of block mappings."""
    out = []
    for value in [v for k, v in _lower(job) if k == "steps" and v is not None]:
        if not isinstance(value, list) or not all(isinstance(step, dict) for step in value):
            return None
        out += value
    return out


def _step_blocks(lines):
    """(column of the `-`, the lines of each step) of a job's lines (from `_job_texts`), the `-` replaced by a space."""
    # only the job's own `steps` key: a deeper line that looks like it is text of another value
    own = next((len(l) - len(l.lstrip()) for l in lines[1:] if l.strip() and not l.lstrip().startswith("#")), 0)
    start = next((i for i, l in enumerate(lines)
                  if re.match(r""" {%d}(["']?)steps\1\s*:\s*(#.*)?$""" % own, l, re.I)), None)
    blocks, dash = [], None
    for line in lines[start + 1:] if start is not None else []:
        body = line.lstrip()
        ind = len(line) - len(body)
        if body and not body.startswith("#"):
            item = body == "-" or body.startswith("- ")
            dash = ind if dash is None and item else dash
            if dash is None or ind < dash or (ind == dash and not item):
                break
            if ind == dash:
                blocks.append([" " * (ind + 1) + body[1:]])
                continue
        if blocks:
            blocks[-1].append(line)
    return dash, blocks


def _step_texts(lines):
    """The text of each step of a job's lines, without its `name:`, dedented. Raw lines, not parsed values: the reader drops
    `#` lines, which inside a multi-line `run:` string are code."""
    dash, blocks = _step_blocks(lines)
    out = []
    for block in blocks:
        key = next((len(l) - len(l.lstrip()) for l in block if l.strip()), 0)
        kept = [l[dash:].rstrip() for l in block if not re.match(" {%d}name\\s*:" % key, l)]
        while kept and (not kept[-1] or (kept[-1].lstrip().startswith("#") and len(kept[-1]) - len(kept[-1].lstrip()) <= 2)):
            kept.pop()
        out.append("\n".join(kept).strip())
    return out


def _strings(value):
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return [value] if isinstance(value, str) else []


def _uses_secret(text):
    if SECRET_USE.search(text):
        return True
    for start in re.finditer(r"\$\{\{", text):
        found = EXPRESSION.match(text, start.start())   # quotes may hold `}}`; unclosed = judge the rest
        if EXPRESSION_SECRET.search(found.group(1) if found else text[start.end():]):
            return True
    return False


def _secret_runs(job, lines, doc):
    """Signatures of the `run:` steps that use a secret: their text plus the `env`/`defaults` they inherit. None = unreadable."""
    steps, texts = _steps(job), _step_texts(lines)
    if steps is None or len(steps) != len(texts):
        return None
    shared = (sorted(_shared(doc).items()), sorted(_shared(job).items()))
    inherited, values = repr(shared), _strings([v for items in shared for _, v in items])
    return Counter((text, inherited) for step, text in zip(steps, texts)
                   if any(k == "run" for k, _ in _lower(step)) and any(map(_uses_secret, [text, *values])))


def _remote_uses(steps):
    return [str(v) for step in steps for k, v in _lower(step) if k == "uses" and not str(v).startswith("./")]


def _action(uses):
    return uses.partition("@")[0].lower()


def _step_parts(block):
    """[(lower-cased key, its raw lines)] of one step block, dedented; the step's own comment lines are dropped."""
    code = [l for l in block if l.strip() and not l.lstrip().startswith("#")]
    column = len(code[0]) - len(code[0].lstrip()) if code else 0
    parts = []
    for line in block:
        body = line.lstrip()
        ind = len(line) - len(body)
        if body.startswith("#") and ind <= column:
            continue
        key = re.match(r"""(["']?)([^"':{]+)\1\s*:(\s|$)""", body) if ind == column else None
        if key:
            parts.append((key.group(2).strip().lower(), [body.rstrip()]))
        elif parts:
            parts[-1][1].append(line[column:].rstrip())
    return [(key, "\n".join(text).rstrip()) for key, text in parts]


def _outline(job, lines, doc):
    """Per step: (signature, its `with:` if it is a checkout else None, is it a `run:` that uses a secret). The signature is the
    step without its `name:` and, for a sha-pinned action, without the sha. None = unreadable."""
    steps, texts, blocks = _steps(job), _step_texts(lines), _step_blocks(lines)[1]
    if steps is None or len(steps) != len(blocks):
        return None
    values = _strings([v for items in (_shared(doc), _shared(job)) for v in items.values()])
    out = []
    for step, text, block in zip(steps, texts, blocks):
        pairs, parts = _lower(step), _step_parts(block)
        if sorted(k for k, _ in pairs) != sorted(k for k, _ in parts):
            return None
        uses = [str(v) for k, v in pairs if k == "uses"]
        action, _, ref = uses[0].partition("@") if len(uses) == 1 else ("", "", "")
        if not action.startswith("./") and SHA.fullmatch(ref):
            path = action.split("/")   # owner and repository ignore case, a directory inside them does not
            pinned = "/".join([p.lower() for p in path[:2]] + path[2:])
            parts = [(k, pinned if k == "uses" else v) for k, v in parts]
        checkout = None
        if "actions/checkout" in map(_action, uses):
            checkout = tuple(v for k, v in parts if k == "with")
        secret = any(k == "run" for k, _ in pairs) and any(map(_uses_secret, [text, *values]))
        out.append((tuple(p for p in parts if p[0] != "name"), checkout, secret))
    return out


def _checkouts(outline):
    return [checkout for _, checkout, _ in outline if checkout is not None]


def _new_ahead_of_a_secret(outline, old):
    """Whether the steps before some secret `run:` step are not, in order, among those before it on the base. Identical
    secret steps are paired first with first, and one without a partner may have no step before it."""
    before = {}
    for i, (signature, _, secret) in enumerate(old):
        if secret:
            before.setdefault(signature, []).append([s for s, _, _ in old[:i]])
    for i, (signature, _, secret) in enumerate(outline):
        if secret:
            earlier = before.get(signature)
            rest = iter(earlier.pop(0) if earlier else ())
            if not all(s in rest for s, _, _ in outline[:i]):   # `in` consumes `rest`: a subsequence test
                return True
    return False


def step_problems(job, lines, doc, old_job, old_lines, old_doc):
    """A job that runs steps: no new remote step, no new or changed `run:` step that uses a secret, and against a base job no
    changed checkout `with:` and nothing new ahead of a secret `run:` step."""
    runs, outline = _secret_runs(job, lines, doc), _outline(job, lines, doc)
    if runs is None or outline is None:
        return ["`steps` is not a plain block list, so it cannot be judged"]
    old_runs, old_uses = Counter(), []
    if old_job is not None:
        old_runs = _secret_runs(old_job, old_lines, old_doc) or Counter()
        old_uses = _remote_uses(_steps(old_job) or [])
    uses = _remote_uses(_steps(job))
    spare = Counter(map(_action, old_uses))
    out = []
    for value in sorted(uses, key=lambda u: u not in old_uses):   # unchanged steps claim their base step first
        if spare[_action(value)] > 0 and (value in old_uses or SHA.fullmatch(value.rpartition("@")[2])):
            spare[_action(value)] -= 1
        else:
            out.append(f"has a new remote step {value} (the owner merges it)")
    if runs - old_runs:
        out.append("has a new or changed `run:` step that uses a secret (the owner merges it)")
    if old_job is not None:
        old = _outline(old_job, old_lines, old_doc) or []
        if _checkouts(outline) != _checkouts(old):
            out.append("adds, removes or changes the `with:` of a checkout step (the owner merges it)")
        if _new_ahead_of_a_secret(outline, old):
            out.append("has a new, changed or moved step ahead of a `run:` step that uses a secret (the owner merges it)")
    return out


def _has_toolkit_ref(job):
    return any(k == "with" and isinstance(v, dict) and any(n == "toolkit_ref" for n, _ in _lower(v)) for k, v in _lower(job))


def ref_problems(job):
    """`with.toolkit_ref`, when set, must be the ref of the job's `uses:`."""
    pairs = _lower(job)
    refs = {u.rpartition("@")[2] if "@" in u else "main" for k, u in pairs if k == "uses" and isinstance(u, str)}
    out = []
    for key, value in pairs:
        if key == "with" and not isinstance(value, dict):
            out.append("`with` is not a block mapping (pass each one by name)")
        elif key == "with":
            out += [f"with.toolkit_ref is {v}, not {' or '.join(sorted(refs))} as its `uses:` says"
                    for k, v in _lower(value) if k == "toolkit_ref" and (len(refs) != 1 or v not in tuple(refs))]
    return out


def shape_problems(job, old_job=None):
    """Why an added or changed allowed job that calls a reusable workflow does not have the shape of such a call."""
    pairs = _lower(job)
    extra = sorted(k for k, _ in pairs if k not in CALL_KEYS)
    out = [f"calls a reusable workflow but also has {', '.join(extra)}"] if extra else []
    out += ["`secrets` is not a block mapping (pass each one by name)"
            for k, v in pairs if k == "secrets" and not isinstance(v, dict)]
    out += ref_problems(job)
    if old_job is not None and _has_toolkit_ref(old_job) and not _has_toolkit_ref(job):
        out.append("drops with.toolkit_ref, which the base job sets (the called workflow needs it)")
    return out


def _triggers(doc):
    """The trigger names under `on`, or None when they cannot be listed (flow style, or a value that is not a name)."""
    out = []
    for value in [v for k, v in _lower(doc) if k == "on"]:
        out += list(value) if isinstance(value, (dict, list)) else [value]
    ok = all(isinstance(t, str) and t[:1] not in ("[", "{") for t in out)
    return set(out) if ok else None


def _on(doc):
    return [v for k, v in _lower(doc) if k == "on"]


def workflow_problems(doc, old_doc):
    """New triggers of a file whose jobs may use the environment."""
    if old_doc is not None and _on(doc) == _on(old_doc):
        return []
    new = _triggers(doc)
    if new is None:
        return ["workflow level: `on` cannot be judged; write it as a block mapping of triggers"]
    if old_doc is not None:
        return [f"workflow level: new trigger {t} (the owner merges it)" for t in sorted(new - (_triggers(old_doc) or set()))]
    return [f"workflow level: trigger {t} is not one of {', '.join(sorted(SAFE_TRIGGERS))}"
            for t in sorted(new - SAFE_TRIGGERS)]


def _duplicate_key(node, name=None):
    """The first key that a mapping at any depth holds twice after `_lower`, else None. `name`: the key `node` is under."""
    if isinstance(node, list):
        return next((found for v in node if (found := _duplicate_key(v)) is not None), None)
    if not isinstance(node, dict):
        return None
    pairs = _lower(node)
    if name != "env":   # variable names differ by case
        twice = next((k for k, n in Counter(k for k, _ in pairs).items() if n > 1), None)
        if twice is not None:
            return twice
    # under `jobs` a key is a job id, so a job called `env` is not an `env` map
    return next((found for k, v in pairs if (found := _duplicate_key(v, None if name == "jobs" else k)) is not None), None)


def _load(text):
    """(document, jobs mapping). Raises WorkflowError when the jobs cannot be listed, and for the line breaks and keys that the
    module docstring names."""
    if OTHER_BREAK.search(text):
        raise rules.WorkflowError("a line break other than LF or CRLF")
    doc = rules.load_workflow(text.lstrip("\ufeff"))
    twice = _duplicate_key(doc)
    if twice is not None:
        raise rules.WorkflowError(f"duplicate key {twice!r} (upper and lower case are the same)")
    jobs = [v for k, v in _lower(doc) if k == "jobs"] if isinstance(doc, dict) else []
    if len(jobs) != 1 or not isinstance(jobs[0], dict):
        raise rules.WorkflowError("no single block mapping `jobs`")
    return doc, jobs[0]


def _job_texts(text):
    """{job id: its lines}, cut by indentation. Only for text `_load` accepted (no multi-line quotes or flow)."""
    lines = text.lstrip("\ufeff").splitlines()
    start = next((i for i, l in enumerate(lines) if re.match(r"""(["']?)jobs\1\s*:\s*(#.*)?$""", l, re.I)), None)
    out, name, indent = {}, None, None
    for line in lines[start + 1:] if start is not None else []:
        body = line.lstrip()
        if not body or body.startswith("#"):
            if name:
                out[name].append(line)
            continue
        ind = len(line) - len(body)
        if ind == 0:
            break
        indent = ind if indent is None else indent
        if ind <= indent:
            name = body.split(":", 1)[0].strip().strip("'\"")
            out[name] = []
        if name:
            out[name].append(line)
    for block in out.values():
        while block and (not block[-1].strip() or block[-1].lstrip().startswith("#")):
            block.pop()
    return out


def _shared(doc):
    """Workflow-level keys that change what an unchanged job does."""
    return {k: v for k, v in _lower(doc) if k in ("env", "defaults")}


def _toolkit_places(text):
    """A Pin for every place of a workflow that `_load` accepts that says which toolkit commit runs: the `uses:` and
    `with.toolkit_ref` of a job that calls the toolkit, and the `ref` of each checkout step of the toolkit."""
    out = []

    def add(job, place, what, value, path="", name=""):
        value = str(value or "")
        out.append(Pin(job, place, what, path, name, value.lower() if SHA.fullmatch(value.lower()) else value))

    for job_id, job in _load(text)[1].items():
        if not isinstance(job, dict):
            continue
        pairs = _lower(job)
        uses = next((str(v) for k, v in pairs if k == "uses"), "")
        path, _, ref = uses.partition("@")
        path = path.lower()
        args = {n: v for k, m in pairs if k == "with" and isinstance(m, dict) for n, v in _lower(m)}
        called = path.startswith(TOOLKIT_REPO + "/")
        if called:
            add(job_id, "uses", path, ref)
        if called or "toolkit_ref" in args:
            add(job_id, "toolkit_ref", path, args.get("toolkit_ref"))
        for step in _steps(job) or []:
            step = dict(_lower(step))
            if _action(str(step.get("uses"))) != "actions/checkout":
                continue
            with_ = step.get("with")
            if isinstance(with_, str) and TOOLKIT_REPO in with_.lower():
                add(job_id, "flow", "checkout", with_)   # flow style comes back as text, so its ref is not read
            args = dict(_lower(with_)) if isinstance(with_, dict) else {}
            if str(args.get("repository")).lower() == TOOLKIT_REPO:
                add(job_id, "checkout", "checkout", args.get("ref"), str(args.get("path") or ""), str(step.get("name") or ""))
    return out


def _paired(new, old):
    """[(Pin of `new`, the Pin of `old` in the same place or None)]. A checkout step is known by its `with.path`, then its
    `name`, then its position, so whole steps that only change order keep their pins."""
    found, left = {}, list(old)
    for same in (("path", "name", "value"), ("path", "name"), ("path", "value"), ("path",), ("name",), ()):
        for i, pin in enumerate(new):
            if i in found or (same in (("path", "name"), ("name",)) and not pin.name):
                continue
            key = ("job", "place", *same)
            match = next((o for o in left if all(getattr(o, f) == getattr(pin, f) for f in key)), None)
            if match is not None:
                found[i] = match
                left.remove(match)
    return [(pin, found.get(i)) for i, pin in enumerate(new)]


def _before(head, patch):
    """The file where the branch started: GitHub's `patch` applied backwards to `head`. None without a patch that fits."""
    if not patch:
        return None
    lines, out, done = head.split("\n"), [], 0
    for hunk in re.split(r"\n(?=@@ )", patch.removesuffix("\n")):
        header, *body = hunk.split("\n")
        found = HUNK.match(header)
        if not found or any(l[:1] not in (" ", "+", "-", "\\") for l in body):   # a backslash marks a missing last newline
            return None
        old_count, start, new_count = (int(n or 1) for n in found.groups())
        start -= 1 if new_count else 0   # an empty side names the line before it
        was = [l[1:] for l in body if l[:1] in (" ", "-")]
        now = [l[1:] for l in body if l[:1] in (" ", "+")]
        fits = done <= start <= len(lines) and lines[start:start + new_count] == now
        if not fits or (len(was), len(now)) != (old_count, new_count):
            return None
        out += lines[done:start] + was
        done = start + new_count
    return "\n".join(out + lines[done:])


def _places_of(text):
    """The toolkit places of a copy of the file, or None without a readable one."""
    try:
        return None if text is None else _toolkit_places(text)
    except rules.WorkflowError:
        return None


def pin_problems(head, base, older, on_main, patch=None):
    """Why a toolkit pin the PR changes may not merge. `older(sha, pin)`: True when `sha` is an ancestor of `pin`, False
    when it is not, None when unknown (fails). `on_main(sha)`: True when the commit is on the toolkit's main. `patch` is the
    PR's own diff of the file, which tells its changes apart from those of the base branch since the branch started."""
    old = _places_of(base) or []
    start = _places_of(_before(head, patch))
    places = _toolkit_places(head)
    out = []
    for (pin, at_base), (_, at_start) in zip(_paired(places, old), _paired(places, old if start is None else start)):
        if at_start and at_start.value == pin.value:
            continue
        if pin.place == "flow":
            out.append(f"job {pin.job}: has a toolkit checkout whose `with` is in flow style; write it in block form")
            continue
        before = at_base or at_start
        was = before.value if before and SHA.fullmatch(before.value) else None
        if not SHA.fullmatch(pin.value):
            if was:
                what = f"at {pin.value}, which is not a 40 hex sha" if pin.value else "with no ref"
                out.append(f"job {pin.job}: runs the toolkit {what}, where {was} was pinned (a toolkit pin only moves forward)")
            continue
        if on_main(pin.value) is not True:
            out.append(f"job {pin.job}: pins the toolkit at {pin.value}, which is not confirmed to be on {TOOLKIT_BRANCH} "
                       f"of {TOOLKIT_REPO}; pin a commit of {TOOLKIT_BRANCH}")
        if before and before.value == pin.value:
            continue
        against = [was] if was else []
        if not was:
            pins = [o for o in old if o.what == pin.what and SHA.fullmatch(o.value)]
            against = [o.value for o in pins if o.job == pin.job] or [o.value for o in pins]
            if pin.value in against:
                continue
        for other in sorted(set(against)):
            answer = older(pin.value, other)
            if answer is not False:
                why = "older than" if answer is True else "not confirmed to be as new as"
                out.append(f"job {pin.job}: pins the toolkit at {pin.value}, which is {why} {other} "
                           "(a toolkit pin only moves forward)")
                break
    return list(dict.fromkeys(out))


def judge(head, base, environment, allowed_jobs=None, reusables=(), on_main=lambda sha: None):
    """Findings for one workflow: its added or changed jobs and, when `allowed_jobs` is not None (the file is listed in
    `allowed_files`), its workflow level. Raises WorkflowError when the head cannot be read."""
    doc, jobs = _load(head)
    old_doc, old_jobs, old_texts, same_shared = None, {}, {}, False
    if base is not None:
        try:
            old_doc, old_jobs = _load(base)
            old_texts, same_shared = _job_texts(base), _shared(old_doc) == _shared(doc)
        except rules.WorkflowError:
            pass  # base unreadable: every job is judged
    texts = _job_texts(head)
    out = [] if allowed_jobs is None else workflow_problems(doc, old_doc)
    for name, job in jobs.items():
        if same_shared and name in texts and texts[name] == old_texts.get(name):
            continue
        if not isinstance(job, dict):
            out.append(f"job {name}: is not a block mapping, so it cannot be judged")
            continue
        why_not = uses_problems(job, reusables, on_main)
        if name in (allowed_jobs or ()):
            old = old_jobs.get(name) if isinstance(old_jobs.get(name), dict) else None
            if any(k == "uses" for k, _ in _lower(job)):
                why_not += shape_problems(job, old)
            else:
                why_not += step_problems(job, texts.get(name, []), doc, old, old_texts.get(name, []), old_doc)
        else:
            why_not += environment_problems(job, environment)
            if any(k == "uses" and _toolkit_pin(v, reusables) for k, v in _lower(job)):
                why_not += ref_problems(job)
        out += [f"job {name}: {why}" for why in why_not]
    return out


def _allowed_jobs(allowed):
    """{workflow path: set of job ids}, or None when `allowed_files` has the wrong shape."""
    if not isinstance(allowed, list):
        return None
    out = {}
    for entry in allowed:
        if not (isinstance(entry, dict) and set(entry) == {"file", "jobs"} and isinstance(entry["file"], str)
                and isinstance(entry["jobs"], list) and all(isinstance(j, str) for j in entry["jobs"])):
            return None
        out.setdefault(entry["file"], set()).update(entry["jobs"])
    return out


class MergeBotEnvOnly:
    id = "build.merge-bot-env-only"
    forge = "github"
    stage = "build"
    owner = "sre"
    events = frozenset({"pr"})
    requires = frozenset({"changed_files"})

    def run(self, ctx):
        params = ctx.config.params(self.id)
        allowed = params.get("allowed_files")
        environment = params.get("environment", DEFAULT_ENVIRONMENT)
        if allowed is None:
            return Result(self.id, Status.SKIP, ("not configured: set params allowed_files in .botvaerk/config.json",))
        jobs_of = _allowed_jobs(allowed)
        if jobs_of is None:
            return Result(self.id, Status.FAIL, ('params allowed_files must be a list of {"file": path, "jobs": [job ids]}',))
        reusables = params.get("allowed_reusables", [])
        if not isinstance(reusables, list) or not all(
                isinstance(u, str) and (PINNED_REUSABLE.fullmatch(u) or TOOLKIT_REUSABLE.fullmatch(u)) for u in reusables):
            return Result(self.id, Status.FAIL, (
                "params allowed_reusables must be a list of owner/repo/path@<40 hex sha>; only "
                f"{TOOLKIT_REPO}/.github/workflows/<file> may be listed without @<sha>",))
        if not isinstance(environment, str) or not environment.strip():
            return Result(self.id, Status.FAIL, ("params environment must be a non-empty string",))
        environment = environment.strip()
        changes = getattr(ctx, "pr_file_changes", None) or []
        gone = {c["filename"] for c in changes if c.get("status") == "removed"}
        gone |= {c["previous_filename"] for c in changes if c.get("status") == "renamed" and c.get("previous_filename")}
        gone -= {c["filename"] for c in changes if c.get("status") != "removed"}   # a path that is (re)written is judged
        files = sorted({p for p in ctx.changed_files if WORKFLOW.match(p)} - gone)
        if not files:
            return Result(self.id, Status.SKIP, ("the PR adds or changes no workflow file",))
        trusted_read = getattr(ctx, "trusted_read", None)
        may = ", ".join(f"{p} job {j}" for p in sorted(jobs_of) for j in sorted(jobs_of[p])) or "no job"
        renamed = {c["filename"]: c.get("previous_filename") for c in changes if c.get("status") == "renamed"}
        older = lambda sha, pin: ctx.reachable_from(TOOLKIT_REPO, pin, sha)
        on_main = lambda sha: ctx.reachable_from(TOOLKIT_REPO, TOOLKIT_BRANCH, sha)
        errs = []
        for path in files:
            head = ctx.read(path)
            if head is None:
                errs.append(f"{path}: cannot be read at the PR head, so it cannot be judged")
                continue
            try:
                base = trusted_read(path) if trusted_read else None
                found = judge(head, base, environment, jobs_of.get(path), reusables, on_main)
                if base is None and trusted_read and renamed.get(path):
                    base = trusted_read(renamed[path])
                patch = next((c.get("patch") for c in changes if c.get("filename") == path), None)
                back = pin_problems(head, base, older, on_main, patch)
            except (rules.WorkflowError, RecursionError) as e:
                errs.append(f"{path}: cannot be parsed ({e}), so it cannot be judged; write it as plain block YAML")
                continue
            errs += [f"{path} {f}; only {may} may use the environment {environment}" for f in found]
            errs += [f"{path} {f}" for f in back]
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs), f"{len(files)} workflow files")


CHECKS = [MergeBotEnvOnly()]
