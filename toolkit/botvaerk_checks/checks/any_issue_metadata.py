"""An issue has a type, one area: label, one stage: label and an assignee.

Types come from params 'types' (default Feature, Bug, Task). One finding per problem.
"""
from ..api import Result, Status

DEFAULT_TYPES = ["Feature", "Bug", "Task"]


class IssueMetadata:
    id = "any.issue-metadata"
    stage = "any"
    owner = "flow"
    events = frozenset({"stage-move", "weekly", "local"})
    requires = frozenset({"issue"})

    def run(self, ctx):
        if not ctx.issue:
            return Result(self.id, Status.SKIP, ("no issue in context",))
        i = ctx.issue
        types = ctx.config.params(self.id).get("types", DEFAULT_TYPES)
        labels = i.get("labels") or []
        errs = []
        if i.get("type") not in types:
            errs.append(f"set the issue type to one of {', '.join(types)} (now {i.get('type') or 'none'})")
        for prefix in ("area:", "stage:"):
            n = sum(1 for lb in labels if lb.startswith(prefix))
            if n != 1:
                errs.append(f"give the issue exactly one '{prefix}' label (now {n})")
        if not i.get("assignees"):
            errs.append("assign the issue to at least one person")
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs), f"issue #{i.get('number')}")


CHECKS = [IssueMetadata()]
