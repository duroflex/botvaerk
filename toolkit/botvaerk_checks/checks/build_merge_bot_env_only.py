"""Only the merge bot's own jobs may use the environment that holds the push App key (ADR 0889, #370).

A PR fails when it adds or changes a job that, unless `allowed_files` lists that job of that file, names the environment
(`environment:` string or mapping `name:`, any case), has an expression or otherwise non-literal environment (it could resolve
to it), or passes it on as `with.push_environment` to a reusable workflow. Every added or changed job, listed or not, also fails
when its job-level `uses:` is neither a `./.github/workflows/<file>` path nor listed in `allowed_reusables`: a called workflow
from elsewhere (or from another ref of this repository) can declare the environment itself. Workflows are read from the PR head;
a changed workflow the strict reader cannot parse fails (anchors, tags, multi-line quotes or flow collections, several documents,
no `jobs` mapping). A job whose text, and the workflow's `env` and `defaults`, are the same on the trusted base is not judged;
without a base copy it is.
An allowed job is judged by its shape. One that calls a reusable workflow (`uses:`) may hold only the keys of such a call, pass
secrets by name (no `inherit`), keep `with.toolkit_ref` when the base job has it and, when it has one, set it to the sha its `uses:` is pinned to (`main` for a local
path), so a re-pin changes both together. In one that runs steps itself, two things fail against the base copy of the job: a new
remote step (`uses:` of an action the base job does not use that often, or a new ref that is not a 40 hex sha; a sha bump passes)
and a new or changed `run:` step that uses a secret (`secrets` or `github.token` in the step, or in the job's or workflow's `env`).
Without a base copy every such step is new. Everything else in that job is not judged. In a file named in `allowed_files`, a
trigger (`on`) that the base copy does not have fails; without a base copy only the triggers in SAFE_TRIGGERS are allowed.
Params (trusted config only): `allowed_files` (list of `{"file": <workflow path>, "jobs": [<job id>, ...]}`; unset = the check
SKIPs, `[]` = no job is allowed), `allowed_reusables` (list of `owner/repo/path@<40 hex sha>`, default none) and `environment`
(default "merge-bot"). Runs on the `pr` event; the merge bot also runs it itself before it lands a protected-path PR
(botvaerk_merge_bot.env_only_failures), so a PR cannot drop it by editing its own CI job.
"""
import re
from collections import Counter

from ..api import Result, Status
from ..lib import rules

WORKFLOW = re.compile(r"\.github/workflows/[^/]+\.ya?ml\Z")
DEFAULT_ENVIRONMENT = "merge-bot"
LOCAL_REUSABLE = re.compile(r"\./\.github/workflows/[^/@]+\.ya?ml")
PINNED_REUSABLE = re.compile(r"[\w.-]+/[\w.-]+/[^@\s]+@[0-9a-f]{40}")
CALL_KEYS = {"name", "if", "needs", "permissions", "concurrency", "uses", "with", "secrets"}   # a job that calls a reusable workflow
SHA = re.compile(r"[0-9a-f]{40}")
SECRET_USE = re.compile(r"\bsecrets\s*[.\[]|\(\s*secrets\s*\)|\bgithub\s*(\.\s*token\b|\[\s*'token')", re.I)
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


def uses_problems(job, reusables):
    """A job-level `uses:` must be a local workflow path or an exactly listed, pinned one."""
    return [f"uses {value}, which is neither a ./.github/workflows/ path nor listed in params allowed_reusables"
            for key, value in _lower(job)
            if key == "uses" and not (isinstance(value, str) and (LOCAL_REUSABLE.fullmatch(value) or value in reusables))]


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


def _step_texts(lines):
    """The text of each step of a job's lines (from `_job_texts`), without its `name:`, dedented. Raw lines, not parsed values:
    the reader drops `#` lines, which inside a multi-line `run:` string are code."""
    start = next((i for i, l in enumerate(lines) if re.match(r"""\s+(["']?)steps\1\s*:\s*(#.*)?$""", l, re.I)), None)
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
    out = []
    for block in blocks:
        key = next((len(l) - len(l.lstrip()) for l in block if l.strip()), 0)
        kept = [l[dash:].rstrip() for l in block if not re.match(" {%d}name\\s*:" % key, l)]
        while kept and (not kept[-1] or (kept[-1].lstrip().startswith("#") and len(kept[-1]) - len(kept[-1].lstrip()) <= 2)):
            kept.pop()
        out.append("\n".join(kept).strip())
    return out


def _secret_runs(job, lines, doc):
    """Signatures of the `run:` steps that use a secret: their text plus the `env`/`defaults` they inherit. None = unreadable."""
    steps, texts = _steps(job), _step_texts(lines)
    if steps is None or len(steps) != len(texts):
        return None
    inherited = repr((sorted(_shared(doc).items()), sorted(_shared(job).items())))
    return Counter((text, inherited) for step, text in zip(steps, texts)
                   if any(k == "run" for k, _ in _lower(step)) and SECRET_USE.search(text + inherited))


def _remote_uses(steps):
    return [str(v) for step in steps for k, v in _lower(step) if k == "uses" and not str(v).startswith("./")]


def _action(uses):
    return uses.partition("@")[0].lower()


def step_problems(job, lines, doc, old_job, old_lines, old_doc):
    """A job that runs steps: no new remote step, no new or changed `run:` step that uses a secret."""
    runs = _secret_runs(job, lines, doc)
    if runs is None:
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
    return out


def _has_toolkit_ref(job):
    return any(k == "with" and isinstance(v, dict) and any(n == "toolkit_ref" for n, _ in _lower(v)) for k, v in _lower(job))


def shape_problems(job, old_job=None):
    """Why an added or changed allowed job that calls a reusable workflow does not have the shape of such a call."""
    pairs = _lower(job)
    uses = [v for k, v in pairs if k == "uses"]
    extra = sorted(k for k, _ in pairs if k not in CALL_KEYS)
    out = [f"calls a reusable workflow but also has {', '.join(extra)}"] if extra else []
    refs = {u.rpartition("@")[2] if "@" in u else "main" for u in uses if isinstance(u, str)}
    for key, value in pairs:
        if key in ("secrets", "with") and not isinstance(value, dict):
            out.append(f"`{key}` is not a block mapping (pass each one by name)")
        elif key == "with":
            out += [f"with.toolkit_ref is {v}, not {' or '.join(sorted(refs))} as its `uses:` says"
                    for k, v in _lower(value) if k == "toolkit_ref" and (len(refs) != 1 or v not in tuple(refs))]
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


def _load(text):
    """(document, jobs mapping). Raises WorkflowError when the jobs cannot be listed."""
    doc = rules.load_workflow(text.lstrip("\ufeff"))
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


def judge(head, base, environment, allowed_jobs=None, reusables=()):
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
        why_not = uses_problems(job, reusables)
        if name in (allowed_jobs or ()):
            old = old_jobs.get(name) if isinstance(old_jobs.get(name), dict) else None
            if any(k == "uses" for k, _ in _lower(job)):
                why_not += shape_problems(job, old)
            else:
                why_not += step_problems(job, texts.get(name, []), doc, old, old_texts.get(name, []), old_doc)
        else:
            why_not += environment_problems(job, environment)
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
        if not isinstance(reusables, list) or not all(isinstance(u, str) and PINNED_REUSABLE.fullmatch(u) for u in reusables):
            return Result(self.id, Status.FAIL, ("params allowed_reusables must be a list of owner/repo/path@<40 hex sha>",))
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
        errs = []
        for path in files:
            head = ctx.read(path)
            if head is None:
                errs.append(f"{path}: cannot be read at the PR head, so it cannot be judged")
                continue
            try:
                found = judge(head, trusted_read(path) if trusted_read else None, environment,
                              jobs_of.get(path), reusables)
            except (rules.WorkflowError, RecursionError) as e:
                errs.append(f"{path}: cannot be parsed ({e}), so it cannot be judged; write it as plain block YAML")
                continue
            errs += [f"{path} {f}; only {may} may use the environment {environment}" for f in found]
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs), f"{len(files)} workflow files")


CHECKS = [MergeBotEnvOnly()]
