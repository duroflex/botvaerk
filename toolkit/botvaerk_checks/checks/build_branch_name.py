"""The branch is named <prefix><type>-[<issue>-]<topic> with an allowed type and a clean topic.

Params (build.branch-name): prefix (default claude/), types (default feat,fix,chore,docs,eval,sec),
require_issue_types (default feat,fix). Dependabot branches pass. Closes-vs-branch is build.pr-closes.
"""
import re

from ..api import Result, Status

TOPIC = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
ISSUE_TOPIC = re.compile(r"^([0-9]+)-(.+)$")


def _list(value, default):
    if value is None:
        value = default
    if isinstance(value, str):
        value = value.split(",")
    return [v.strip() for v in value if str(v).strip()]


class BranchName:
    id = "build.branch-name"
    stage = "build"
    owner = "developer"
    events = frozenset({"pr", "local"})
    requires = frozenset({"pr"})

    def run(self, ctx):
        if not ctx.pr:
            return Result(self.id, Status.SKIP, ("no pull request in context",))
        p = ctx.config.params(self.id)
        prefix = p.get("prefix", "claude/")
        types = _list(p.get("types"), "feat,fix,chore,docs,eval,sec")
        need_issue = _list(p.get("require_issue_types"), "feat,fix")
        ref = ctx.pr.get("head_ref", "")
        ev = f"branch {ref}"
        if ref.startswith("dependabot/"):
            return Result(self.id, Status.PASS, evidence=ev)
        shape = f"{prefix}<type>-<issue>-<topic> or {prefix}<type>-<topic>"
        if not ref.startswith(prefix):
            return self.fail(f"Branch '{ref}' must start with '{prefix}' (or be a dependabot branch). Expected {shape}", ev)
        rest = ref[len(prefix):]
        typ, sep, after = rest.partition("-")
        if not sep:
            return self.fail(f"Branch '{ref}' has no topic. Expected {shape}", ev)
        if typ not in types:
            return self.fail(f"Type '{typ}' is not allowed. Allowed types: {','.join(types)}", ev)
        m = ISSUE_TOPIC.match(after)
        issue, topic = (m.group(1), m.group(2)) if m else ("", after)
        if not TOPIC.match(topic):
            return self.fail(f"Topic '{topic}' must be lowercase letters, digits and single dashes (a-z, 0-9, -)", ev)
        if not issue and typ in need_issue:
            return self.fail(f"Type '{typ}' needs an issue number: {prefix}{typ}-<issue>-<topic>, e.g. {prefix}{typ}-57-{topic}", ev)
        return Result(self.id, Status.PASS, evidence=ev)

    def fail(self, msg, ev):
        return Result(self.id, Status.FAIL, (msg,), ev)


CHECKS = [BranchName()]
