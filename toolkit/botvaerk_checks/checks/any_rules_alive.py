"""Every declared rule is alive: decided, enforced, wired into a workflow, really run, recently, and the run link posted.

Reads `.botvaerk/rules.json` (schema toolkit/schema/rules.v1.json) from the BASE commit (the trusted root), never from the
PR head: a PR that deletes, empties or edits the file is still judged by the old one (build.rule-change-notice shows the
change). No rules file: FAIL when the project's trusted config (params for this check) or manifest says rules are in use,
else SKIP with that said. A rule is flagged when it has no real decision, no enforcement, names a check or workflow that
does not exist or is not wired, has no real Actions run link, ran in the future or longer ago than max_age_days, or its run
link was not posted at its decision. When the context can ask GitHub, the run is verified (success, the enforcing workflow,
the date of last_run); offline, only the link syntax is checked and the output says so. Params: default_max_age_days (1..365,
default 30), required (true: a missing rules file fails). Findings are listed per role.
"""

from .. import roles, runner
from ..api import Result, Status
from ..lib import rules as rl

WORKFLOW_DIR = ".github/workflows/"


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
        text = _trusted_read(ctx, rl.PATH)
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
        verifier = _verifier(ctx)
        flagged = rl.by_role(
            rules, check_exists=lambda c: c in objects,
            check_wired=lambda c: rl.wired_workflows(c, objects.get(c), workflows),
            workflow_problem=lambda p: rl.workflow_problem(p, lambda q: ctx.trusted_read(q)),
            today=today, default_max_age=default_age, verify_run=verifier,
            adr_exists=lambda p: ctx.trusted_read(p) is not None or ctx.read(p) is not None)
        mode = "run links verified via the GitHub API" if verifier else "OFFLINE: run links checked by syntax only, not verified against GitHub"
        evidence = f"{len(rules)} rules, read from the base commit; {mode}"
        if not flagged:
            return Result(self.id, Status.PASS, evidence=evidence)
        findings = tuple(f"[{role}] {sentence}" for role in sorted(flagged) for _, _, sentence in flagged[role])
        status = Status.FAIL if rl.blocking(flagged) else Status.WARN
        return Result(self.id, status, findings, evidence + "; " + "; ".join(roles.liveness(flagged)))


def _verifier(ctx):
    """verify_run(rule, workflow_paths) -> [problem] using the context's run_info, or None when it cannot ask GitHub."""
    if not getattr(ctx, "can_verify_runs", False):
        return None

    def verify(rule, workflow_paths):
        m = rl.RUN_URL.match(rule["evidence_run"].strip())
        info = ctx.run_info(*m.groups())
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


CHECKS = [RulesAlive()]
