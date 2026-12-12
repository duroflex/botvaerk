"""Every declared rule is alive: enforced, the enforcer exists, it really ran, recently, and the run link was posted.

Reads `.botvaerk/rules.json` (schema toolkit/schema/rules.v1.json). Param default_max_age_days (default 30) applies
to rules without their own max_age_days. A rule is flagged when it has no enforcement, the named check or workflow
does not exist, no real run is recorded, the last run is older than max_age_days, or it is decided but the run
link is not posted at its decision. Findings are listed per role.
"""
import datetime

from .. import roles, runner
from ..api import Result, Status
from ..lib import rules as rl


def builtin_check_ids():
    return {c.id for c in runner.discover(project_dir=None)}


class RulesAlive:
    id = "any.rules-alive"
    stage = "any"
    owner = "flow"
    events = frozenset({"pr", "weekly", "local"})
    requires = frozenset({"tree"})

    def __init__(self, today=None, known_checks=builtin_check_ids):
        self._today, self._known = today, known_checks  # injectable for tests

    def run(self, ctx):
        text = ctx.read(rl.PATH)
        if text is None:
            return Result(self.id, Status.SKIP, (f"no {rl.PATH}; declare the project's rules there",))
        try:
            rules = rl.parse(text)
        except rl.RulesError as e:
            return Result(self.id, Status.FAIL, (str(e),), rl.PATH)
        known = set(self._known())

        def check_exists(cid):
            if cid in known:
                return True
            return cid.startswith("project.") and any(
                p.startswith(".botvaerk/checks/") and p.endswith(".py") and cid in (ctx.read(p) or "") for p in ctx.tree)

        flagged = rl.by_role(
            rules, check_exists=check_exists, workflow_exists=lambda p: p in ctx.tree or ctx.read(p) is not None,
            today=self._today or datetime.date.today(),
            default_max_age=ctx.config.params(self.id).get("default_max_age_days", rl.DEFAULT_MAX_AGE_DAYS))
        evidence = f"{len(rules)} rules"
        if not flagged:
            return Result(self.id, Status.PASS, evidence=evidence)
        findings = tuple(f"[{role}] {sentence}" for role in sorted(flagged) for _, _, sentence in flagged[role])
        return Result(self.id, Status.FAIL, findings, evidence + "; " + "; ".join(roles.liveness(flagged)[i] for i, (n, _) in enumerate(roles.ROLES) if n in flagged))


CHECKS = [RulesAlive()]
