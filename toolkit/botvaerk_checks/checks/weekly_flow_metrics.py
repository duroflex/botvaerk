"""The flow policy holds (weekly): class label, blocked reason and owner, age, WIP cap, Little's law.

Reads `ctx.flow_data` (open issues and recently closed ones with their label events, see lib/flow.py) and the profile
section 'Flow policy' for the numbers. FAIL lists each breach, one sentence each. SKIP when no flow data is available.
Policy: plugins/botvaerk/skills/flow/references/flow-policies.md.
"""
import datetime

from ..api import Result, Status
from ..lib import flow


class FlowMetrics:
    id = "weekly.flow-metrics"
    stage = "weekly"
    owner = "flow"
    events = frozenset({"weekly", "local"})
    requires = frozenset({"flow_data", "profile"})

    def run(self, ctx):
        data = ctx.flow_data
        if not data or not data.get("items"):
            return Result(self.id, Status.SKIP, ("no issues were read, so there is no flow to judge",))
        now = datetime.datetime.fromisoformat(data["now"]) if data.get("now") else datetime.datetime.now(datetime.timezone.utc)
        m = flow.metrics(data["items"], now, flow.policy_from_profile(ctx.profile), data.get("runner_queue"), data.get("prs", ()))
        found = flow.findings(data["items"], m)
        return Result(self.id, Status.FAIL if found else Status.PASS, tuple(found),
                      f"{len(data['items'])} issues, WIP {m['wip']}, {m['window_done']} PRs merged in {m['window_days']} days")


CHECKS = [FlowMetrics()]
