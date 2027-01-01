"""Every declared rule is alive: decided, enforced, wired into a workflow, really run, recently, and the run link posted.

Reads `.botvaerk/rules.json` (schema toolkit/schema/rules.v1.json) from the BASE commit (the trusted root), never from the
PR head: a PR that deletes, empties or edits the file is still judged by the old one (build.rule-change-notice shows the
change). No rules file: FAIL when the project's trusted config (params for this check) or manifest says rules are in use,
else SKIP with that said. A rule is flagged when it has no real decision, no enforcement, names a check or workflow that
does not exist or is not wired, has no real Actions run link, ran in the future or longer ago than max_age_days, or its run
link was not posted at its decision.

What is verified, exactly. With a GitHub context (token): evidence_run belongs to THIS repository, exists, concluded success,
is a run of the enforcing workflow and ran on the last_run date; run_posted_at is an issue, PR or ADR link of this repository
whose body, a comment or text contains the evidence_run link, and it is the decision thread itself or a thread the decision
links to. Wiring is read from the base workflows and counts only through
two structured forms, everything else is not wired (fail closed): (1) a job that `uses:` exactly `<owner of this repository>/botvaerk/.github/workflows/reusable-toolkit-pr.yml@<40-hex
sha>` (the local file when the repository is botvaerk itself; a toolkit-v* tag is mutable and not accepted), with `with.toolkit_ref` the same sha and `with.event` an event the check
handles (botvaerk itself may leave toolkit_ref out on the local file); `with` may hold nothing else (reusable-toolkit-pr.yml has no `only` input: it runs every check of the event); (2) a step whose `run:` is ONE line, exactly
`python3 -P|-I -m botvaerk_checks run --event <ev> --only <id> --context github --trusted-root <R>` plus known flags (`--repo --pr --base --body-file --stage --data-root --format`),
optionally after `env`/`VAR=x`, with no shell operator, backslash, glob or quote (except a `$VAR` value in double quotes; an unquoted `$VAR` is refused), no `--help` or `--fixture`.
<R> is an absolute path or `"$RUNNER_TEMP"` (with plain sub-folders); `.`, a relative path, `$GITHUB_WORKSPACE`, the workspace itself, a `..` path and the head are refused.
Job and step must have no `if` (or exactly `true`), no `continue-on-error`, no `shell` (also not in `defaults.run`), no `env:` (workflow, job or step) setting PATH,
BASH_ENV, PYTHON*, LD_* or GH_HOST (nor inline), and the workflow a trigger that runs the event (pull_request, pull_request_target, merge_group or workflow_call
for pr; schedule, workflow_dispatch or workflow_call for weekly). The YAML reader refuses several documents, tabs, duplicate keys, anchors, aliases, tags, flow-style steps,
escapes in double quotes, quoted keys that are not one plain word (so `"\\x69f"` is not `if`) and scalars that continue on the next line. An ADR,
and its text, is read from the trusted root only; an issue or ADR with an empty text does not contain the run link.
NOT verified: that the run really exercised the rule (only that the enforcing workflow ran and passed), who wrote the
comment, that the checks in the run were not weakened, what `python3` or PYTHONPATH resolve to on the runner, steps before the command, branch or path filters and `types:` filters of the trigger (`pull_request: types: [closed]` still counts), an empty `strategy.matrix`, a workflow that is only `workflow_call` (nobody may call it), `needs`/`environment` gates, and what an `if`
expression with a runtime value evaluates to. Offline (fixture, local, no token) none of that is looked up,
only the link syntax: the output says UNVERIFIED and the status is WARN, never PASS, unless trusted params set
allow_unverified: true. Without a trusted root and with a rules file in the head the check FAILs (head rules would judge
themselves). Params: default_max_age_days (1..365, default 30), required (true: a missing rules file fails), allow_unverified,
report_only (bool, default false; true: flags that would FAIL come back as WARN, with a leading "REPORT ONLY: n flag(s) would FAIL"
line; a missing or empty file, a parse error, a missing trusted root and a non-bool value still FAIL; a temporary state, see
toolkit/README.md). All params come from the trusted config, so a PR cannot set report_only. Findings are listed per role.
"""

from .. import roles, runner
from ..api import Result, Status
from botvaerk_forge import ForgeError
from ..lib import rules as rl

WORKFLOW_DIR = ".github/workflows/"
FAILED = object()  # a lookup that errored: not the same as an empty or missing text


def builtin_check_ids():
    return {c.id for c in runner.discover(project_dir=None)}


def _trusted_read(ctx, path):
    return ctx.trusted_read(path) if hasattr(ctx, "trusted_read") else None


def rules_in_use(ctx, params):
    """True when the trusted config or manifest says the project uses rules.json."""
    if params.get("required") is True:
        return True
    manifest = _trusted_read(ctx, ".botvaerk/manifest.json") or ""
    return "any.rules-alive" in manifest or rl.PATH in manifest


class RulesAlive:
    id = "any.rules-alive"
    forge = "github"
    stage = "any"
    owner = "flow"
    events = frozenset({"pr", "weekly", "local"})
    requires = frozenset({"tree"})

    def __init__(self, today=None, known_checks=None):
        self._today, self._known = today, known_checks  # injectable for tests

    def _check_objects(self, ctx):
        """{id: check or None} the runner discovered from the trusted root (built-ins only when the context has none)."""
        injected = self._known() if self._known else None
        if injected is not None:
            return {c: None for c in injected} if not isinstance(injected, dict) else injected
        registry = getattr(ctx, "trusted_checks", None)
        return dict(registry) if registry else {c: None for c in builtin_check_ids()}

    def run(self, ctx):
        params = ctx.config.params(self.id)
        try:
            report_only = rl.check_report_only(params.get("report_only"))
        except rl.RulesError as e:
            return Result(self.id, Status.FAIL, (str(e),), rl.PATH)
        text = _trusted_read(ctx, rl.PATH)
        if text is None and not getattr(ctx, "has_trusted_root", False) and ctx.read(rl.PATH) is not None:
            return Result(self.id, Status.FAIL, (f"{rl.PATH} exists in the PR head but there is no trusted root (base checkout), so the rules "
                                                "cannot be read from the base and would judge themselves. Pass --trusted-root with the base checkout.",), rl.PATH)
        if text is None:
            if rules_in_use(ctx, params):
                return Result(self.id, Status.FAIL, (f"{rl.PATH} is missing at the base commit, but this project declares rules in use "
                                                    "(manifest or params). A PR cannot delete the rules; restore the file.",), rl.PATH)
            return Result(self.id, Status.SKIP, (f"no {rl.PATH} at the base commit and no manifest or params say rules are in use; "
                                                "add the file to start declaring rules, or set params required: true to make it mandatory",))
        try:
            rules = rl.parse(text)
            default_age = rl.check_default_max_age(params.get("default_max_age_days"))
        except rl.RulesError as e:
            return Result(self.id, Status.FAIL, (str(e),), rl.PATH)
        if not rules:
            return Result(self.id, Status.FAIL, (f"{rl.PATH} declares no rules; an empty file proves nothing. List the agreed rules or remove the file.",), rl.PATH)
        today = self._today or rl.utc_today()
        objects = self._check_objects(ctx)
        workflows = {p: ctx.trusted_read(p) or "" for p in ctx.trusted_list(WORKFLOW_DIR) if p.endswith((".yml", ".yaml"))}
        notes = []
        verifier, posted = _verifier(ctx, notes), _posted_verifier(ctx, notes)
        flagged = rl.by_role(
            rules, check_exists=lambda c: c in objects,
            check_wired=lambda c: rl.wired_workflows(c, objects.get(c), workflows, getattr(ctx, "repo", None)),
            workflow_problem=lambda p: rl.workflow_problem(p, lambda q: ctx.trusted_read(q)),
            today=today, default_max_age=default_age, verify_run=verifier, verify_posted=posted,
            adr_exists=lambda p: ctx.trusted_read(p) is not None)  # the base only: a PR cannot add the ADR that vouches for itself
        unverified = verifier is None or bool(notes)
        if verifier is None:
            mode = "UNVERIFIED (OFFLINE): run links and posting places checked by syntax only, not looked up on GitHub"
        elif notes:
            mode = "UNVERIFIED: " + "; ".join(sorted(set(notes)))
        else:
            mode = "run links and where they were posted verified via the GitHub API"
        evidence = f"{len(rules)} rules, read from the base commit; {mode}"
        findings = tuple(f"[{role}] {sentence}" for role in sorted(flagged) for _, _, sentence in flagged[role])
        evidence += ("; " + "; ".join(roles.liveness(flagged))) if flagged else ""
        if flagged:
            if report_only and rl.blocking(flagged):
                lead = f"REPORT ONLY: {rl.blocking_count(flagged)} flag(s) would FAIL"
                return Result(self.id, Status.WARN, (lead,) + findings, evidence)
            return Result(self.id, Status.FAIL if rl.blocking(flagged) else Status.WARN, findings, evidence)
        if unverified and params.get("allow_unverified") is not True:
            return Result(self.id, Status.WARN, (f"UNVERIFIED: {mode.split(': ', 1)[1]}; the rules look alive on paper only. Run with a GitHub token "
                                                  "(--context github) or set params allow_unverified: true in the trusted config",), evidence)
        return Result(self.id, Status.PASS, evidence=evidence)


def _same_repo(a, b):
    return bool(a) and bool(b) and a.lower() == b.lower()


def _verifier(ctx, notes):
    """verify_run(rule, workflow_paths) -> [problem] using the context's run_info, or None when it cannot ask GitHub."""
    if not getattr(ctx, "can_verify_runs", False):
        return None

    def verify(rule, workflow_paths):
        m = rl.RUN_URL.match(rule["evidence_run"].strip())
        owner, repo, run_id = m.groups()
        here = getattr(ctx, "repo", None)
        if not _same_repo(f"{owner}/{repo}", here):
            return [f"is a run of {owner}/{repo}, not of this repository ({here or 'unknown'}); link a run of this repository"]
        try:
            info = ctx.run_info(owner, repo, run_id)
        except ForgeError as e:
            if e.unreadable:
                return ["could not be verified: the run lookup gave an unreadable answer"]
            notes.append("the run lookup was refused or failed (the workflow token needs actions: read)")
            return []
        if not info:
            return ["does not exist on GitHub; link a real run"]
        out = []
        if info.get("conclusion") != "success":
            out.append(f"concluded {info.get('conclusion') or info.get('status')!r}, not success; link a green run")
        path = str(info.get("path") or "").split("@")[0]
        if workflow_paths and path not in workflow_paths:
            out.append(f"ran workflow '{path or info.get('name')}', not the enforcing one ({', '.join(workflow_paths)})")
        last = rl.parse_date(rule.get("last_run"))
        days = {rl.parse_date(info.get(k)) for k in ("run_started_at", "created_at", "updated_at")} - {None}
        if last not in days:
            out.append(f"ran on {', '.join(sorted(str(d) for d in days)) or 'an unknown date'} (UTC), not on last_run {last}; set last_run to the run date")
        return out
    return verify


def _posted_verifier(ctx, notes):
    """verify_posted(rule) -> [problem]: run_posted_at is an issue, PR or ADR of this repository that holds the evidence_run link,
    and is the decision itself or is linked from the decision. None when the context cannot ask GitHub."""
    if not getattr(ctx, "can_verify_runs", False):
        return None
    here = getattr(ctx, "repo", None)

    def text_of(ref):
        """Text of the thread or ADR; None when it does not exist; FAILED when the lookup failed; '' is a real, empty text."""
        kind, repo, what = ref
        if kind == "adr":
            return ctx.trusted_read(what)  # the base only, never the PR head
        try:
            texts = ctx.thread_texts(repo, what)
        except ForgeError as e:
            if e.unreadable:
                raise

            notes.append("the issue and PR lookup failed (the workflow token needs issues: read)")
            return FAILED
        return None if texts is None else "\n".join(texts)

    def verify(rule):
        try:
            return look(rule)
        except ForgeError:   # only the unreadable answers get this far
            return ["could not be verified: the issue and PR lookup gave an unreadable answer"]

    def look(rule):
        run, posted = str(rule.get("evidence_run") or "").strip(), rule["run_posted_at"].strip()
        if not rl.run_base_url(run):
            return []  # no real run link: reported as no-run, there is nothing to look for
        ref = rl.posted_ref(posted)
        if not ref:
            return ["is not a link to an issue, PR or ADR file on GitHub"]
        if not _same_repo(ref[1], here):
            return [f"points at {ref[1]}, not this repository ({here or 'unknown'}); post the run link in this repository"]
        text = text_of(ref)
        if text is None:
            return [f"{posted} does not exist"]
        if text is FAILED:
            return []  # reported as UNVERIFIED through notes
        if not rl.mentions_run(text, run):
            return [f"{posted} does not contain the evidence_run link; post {run} there"]
        kind, value = rl.decision_kind(rule)
        dref = rl.posted_ref(value) if kind == "url" else (("adr", here, value) if kind == "adr" else None)
        if not dref:
            return [f"cannot be tied to the decision {value!r}: the decision is not an issue, PR or ADR of this repository"]
        if not _same_repo(dref[1], here):
            return [f"cannot be tied to the decision: it is in {dref[1]}, not this repository ({here or 'unknown'})"]
        if dref[0] == ref[0] and dref[2] == ref[2] and _same_repo(dref[1], ref[1]):
            return []  # posted in the decision thread itself
        dtext = text_of(dref)
        if dtext is None:
            return [f"cannot be tied to the decision: {value} does not exist"]
        if dtext is not FAILED and not rl.mentions_ref(dtext, ref):
            return [f"{posted} is not the decision thread {value} and the decision does not link to it; post the run link in the decision "
                    "thread, or link the posting thread from the decision"]
        return []
    return verify


CHECKS = [RulesAlive()]
