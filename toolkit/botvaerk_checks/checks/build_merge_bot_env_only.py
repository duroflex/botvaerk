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
secrets by name (no `inherit`) and, when it has `with.toolkit_ref`, set it to the sha its `uses:` is pinned to (`main` for a local
path), so a re-pin changes both together. One that runs steps itself may not be added or changed at all: any step could reach the
key, so the owner merges such a change. In a file named in `allowed_files` the keys outside `jobs` and `name` (`on`, `env`,
`permissions`, ...) must equal the base copy; without a base copy only the triggers in SAFE_TRIGGERS are allowed.
Params (trusted config only): `allowed_files` (list of `{"file": <workflow path>, "jobs": [<job id>, ...]}`; unset = the check
SKIPs, `[]` = no job is allowed), `allowed_reusables` (list of `owner/repo/path@<40 hex sha>`, default none) and `environment`
(default "merge-bot"). Runs on the `pr` event; the merge bot also runs it itself before it lands a protected-path PR
(botvaerk_merge_bot.env_only_failures), so a PR cannot drop it by editing its own CI job.
"""
import re

from ..api import Result, Status
from ..lib import rules

WORKFLOW = re.compile(r"\.github/workflows/[^/]+\.ya?ml\Z")
DEFAULT_ENVIRONMENT = "merge-bot"
LOCAL_REUSABLE = re.compile(r"\./\.github/workflows/[^/@]+\.ya?ml")
PINNED_REUSABLE = re.compile(r"[\w.-]+/[\w.-]+/[^@\s]+@[0-9a-f]{40}")
CALL_KEYS = {"name", "if", "needs", "permissions", "concurrency", "uses", "with", "secrets"}   # a job that calls a reusable workflow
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


def shape_problems(job):
    """Why an added or changed job that may use the environment does not have a shape that can be allowed."""
    pairs = _lower(job)
    uses = [v for k, v in pairs if k == "uses"]
    if not uses:
        return ["runs steps of its own and may use the environment, so it cannot be added or changed here (the owner merges it)"]
    extra = sorted(k for k, _ in pairs if k not in CALL_KEYS)
    out = [f"calls a reusable workflow but also has {', '.join(extra)}"] if extra else []
    refs = {u.rpartition("@")[2] if "@" in u else "main" for u in uses if isinstance(u, str)}
    for key, value in pairs:
        if key in ("secrets", "with") and not isinstance(value, dict):
            out.append(f"`{key}` is not a block mapping (pass each one by name)")
        elif key == "with":
            out += [f"with.toolkit_ref is {v}, not {' or '.join(sorted(refs))} as its `uses:` says"
                    for k, v in _lower(value) if k == "toolkit_ref" and (len(refs) != 1 or v not in tuple(refs))]
    return out


def _outside_jobs(doc):
    return sorted(((k, v) for k, v in _lower(doc) if k not in ("jobs", "name")), key=lambda pair: pair[0])


def workflow_problems(doc, old_doc):
    """Workflow-level changes of a file whose jobs may use the environment."""
    if old_doc is not None:
        old, new = _outside_jobs(old_doc), _outside_jobs(doc)
        if old == new:
            return []
        keys = sorted({k for k, v in old + new if (k, v) not in old or (k, v) not in new})
        return [f"workflow level: {', '.join(keys)} differs from the base (the owner merges such a change)"]
    triggers = []
    for value in [v for k, v in _lower(doc) if k == "on"]:
        triggers += list(value) if isinstance(value, (dict, list)) else [value]
    return [f"workflow level: trigger {t} is not one of {', '.join(sorted(SAFE_TRIGGERS))}"
            for t in triggers if not (isinstance(t, str) and t in SAFE_TRIGGERS)]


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
    old_doc, old_texts, same_shared = None, {}, False
    if base is not None:
        try:
            old_doc, _ = _load(base)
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
            why_not += shape_problems(job)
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
