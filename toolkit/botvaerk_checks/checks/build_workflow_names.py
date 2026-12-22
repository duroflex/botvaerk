"""Every workflow has a namespace: `name: "<Group>: <What>"` and the file name is its slug + `.yml` (#386).

The groups come from `.botvaerk/workflow-groups.json` (`{"groups": [...]}`), read from the trusted root, so a PR cannot
widen its own list; without the file the check SKIPs (opt-in). `<What>` starts with a capital or a digit; the slug is the
display name lowercased, with `: ` and spaces turned into `-`. The group `Reusable` is for workflows whose only trigger is
`workflow_call`, and every such workflow belongs to it. A workflow this reader cannot parse FAILs.
"""
import re

from .. import strict_json
from ..api import Result, Status
from ..lib import rules
from .build_actions_pinned import is_workflow

PATH = ".botvaerk/workflow-groups.json"
REUSABLE = "Reusable"
NAME = re.compile(r"^([A-Za-z]+): ([A-Z0-9][A-Za-z0-9]*(?:[ -][A-Za-z0-9]+)*)$")


def slug(name):
    return name.lower().replace(": ", "-").replace(" ", "-")


def parse_groups(text):
    """The list of groups, or None when the file is not `{"groups": [<text>, ...]}`."""
    try:
        data = strict_json.loads(text)
    except (ValueError, RecursionError):
        return None
    groups = data.get("groups") if isinstance(data, dict) else None
    if not isinstance(groups, list) or not groups or not all(isinstance(g, str) and g for g in groups):
        return None
    return groups


def problems(path, text, groups):
    """Plain sentences about one workflow file; empty when it follows the convention."""
    try:
        doc = rules.load_workflow(text or "")
    except (rules.WorkflowError, RecursionError) as e:
        return [f"{path} cannot be read ({e}); write it as plain block-style YAML"]
    name = doc.get("name") if isinstance(doc, dict) else None
    if not isinstance(name, str) or not name:
        return [f'{path} has no name; add name: "<Group>: <What>" with a group from {PATH}']
    m = NAME.match(name)
    if not m or m[1] not in groups:
        return [f'{path} is named "{name}"; use "<Group>: <What>" (sentence case) with a group from {PATH}: {", ".join(groups)}']
    out = []
    file_name = path.rsplit("/", 1)[-1]
    if file_name != slug(name) + ".yml":
        out.append(f'{path} is named "{name}", so the file must be {slug(name)}.yml')
    only_call = rules._triggers(doc.get("on")) == {"workflow_call"}
    if only_call and m[1] != REUSABLE:
        out.append(f"{path} is only triggered by workflow_call, so its group is {REUSABLE}")
    if not only_call and m[1] == REUSABLE:
        out.append(f"{path} is in group {REUSABLE}, which is only for workflows whose sole trigger is workflow_call")
    return out


class WorkflowNames:
    id = "build.workflow-names"
    stage = "build"
    owner = "sre"
    events = frozenset({"pr", "local"})
    requires = frozenset({"tree"})

    def run(self, ctx):
        config = getattr(ctx, "trusted_read", ctx.read)(PATH)
        if config is None:
            return Result(self.id, Status.SKIP, (f"no {PATH} at the base: this project has not opted in",))
        groups = parse_groups(config)
        if groups is None:
            return Result(self.id, Status.FAIL, (f'{PATH} must be {{"groups": ["<Group>", ...]}}',), PATH)
        files = [p for p in ctx.tree or [] if is_workflow(p)]
        if not files:
            return Result(self.id, Status.SKIP, ("no workflow files found",))
        found = [x for p in files for x in problems(p, ctx.read(p), groups)]
        if found:
            return Result(self.id, Status.FAIL, tuple(found), f"{len(files)} workflow files")
        return Result(self.id, Status.PASS, evidence=f"{len(files)} workflow files named <Group>: <What>")


CHECKS = [WorkflowNames()]
