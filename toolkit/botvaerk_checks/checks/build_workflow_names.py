"""Every workflow has a namespace: `name: "<Group>: <What>"` and the file name is its slug + `.yml` (#386).

The groups come from `.botvaerk/workflow-groups.json` (`{"groups": [...]}`), read from the trusted root, so a PR cannot
widen its own list; without the file the check SKIPs (opt-in). `<What>` starts with a capital or a digit; the slug is the
display name lowercased, with `: ` and spaces turned into `-`. The group `Reusable` is for workflows whose only trigger is
`workflow_call`, and every such workflow belongs to it. A workflow this reader cannot parse FAILs.

The optional key `names` (`{"release-cut.yml": "Create New Release"}`) lets a file also have its own display name, such as a
button a person presses; a workflow only triggered by `workflow_call` cannot use one. `names` are read from the change itself,
so one PR can add a name and use it (the file is a protected path). A broken entry, an entry without its file, or a name used
twice FAILs.
"""
import re

from .. import strict_json
from ..api import Result, Status
from ..lib import rules
from .build_actions_pinned import is_workflow

PATH = ".botvaerk/workflow-groups.json"
REUSABLE = "Reusable"
NAME = re.compile(r"^([A-Za-z]+): ([A-Z0-9][A-Za-z0-9]*(?:[ -][A-Za-z0-9]+)*)$")
FILE = re.compile(r"[\w.-]+\.ya?ml")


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


def parse_names(text):
    """(`names` as a dict, problems). No file or no `names` key is an empty dict."""
    if text is None:
        return {}, []
    try:
        data = strict_json.loads(text)
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        return {}, [f"{PATH} in this change is not a JSON object"]
    names = data.get("names", {})
    if not isinstance(names, dict) or not all(isinstance(v, str) for v in names.values()):
        return {}, [f'"names" in {PATH} must be a map from workflow file name to display name']
    out = []
    for file_name, name in names.items():
        if not FILE.fullmatch(file_name):
            out.append(f'"names" in {PATH} has the key "{file_name}"; use a plain file name ending in .yml or .yaml')
        if not name.strip() or name.splitlines() != [name]:
            out.append(f'"names" in {PATH} needs a one-line, non-empty name for "{file_name}"')
    for name in sorted({n for n in names.values() if list(names.values()).count(n) > 1}):
        out.append(f'"names" in {PATH} uses the name "{name}" twice')
    return names, out


def duplicates(names, workflows):
    """Sentences for an own name that another workflow already has. workflows: {path: text}."""
    out = []
    for path, text in workflows.items():
        try:
            doc = rules.load_workflow(text or "")
        except (rules.WorkflowError, RecursionError):
            continue  # problems() reports it
        name = doc.get("name") if isinstance(doc, dict) else None
        file_name = path.rsplit("/", 1)[-1]
        out += [f'"names" in {PATH} gives {other} the name "{name}", which {path} already has'
                for other, own in names.items() if own == name and other != file_name]
    return out


def problems(path, text, groups, own=None):
    """Plain sentences about one workflow file; empty when it follows the convention."""
    try:
        doc = rules.load_workflow(text or "")
    except (rules.WorkflowError, RecursionError) as e:
        return [f"{path} cannot be read ({e}); write it as plain block-style YAML"]
    name = doc.get("name") if isinstance(doc, dict) else None
    if not isinstance(name, str) or not name:
        return [f'{path} has no name; add name: "<Group>: <What>" with a group from {PATH}']
    only_call = rules._triggers(doc.get("on")) == {"workflow_call"}
    if name == own and not only_call and not name.startswith(f"{REUSABLE}:"):
        return []
    m = NAME.match(name)
    if not m or m[1] not in groups:
        return [f'{path} is named "{name}"; use "<Group>: <What>" (sentence case) with a group from {PATH}: {", ".join(groups)}']
    out = []
    file_name = path.rsplit("/", 1)[-1]
    if file_name != slug(name) + ".yml":
        out.append(f'{path} is named "{name}", so the file must be {slug(name)}.yml')
    if only_call and m[1] != REUSABLE:
        out.append(f"{path} is only triggered by workflow_call, so its group is {REUSABLE}")
    if not only_call and m[1] == REUSABLE:
        out.append(f"{path} is in group {REUSABLE}, which is only for workflows whose sole trigger is workflow_call")
    return out


class WorkflowNames:
    id = "build.workflow-names"
    forge = "github"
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
        names, found = parse_names(ctx.read(PATH))
        files = {p: ctx.read(p) for p in ctx.tree or [] if is_workflow(p)}
        if not files and not names and not found:
            return Result(self.id, Status.SKIP, ("no workflow files found",))
        file_names = {p.rsplit("/", 1)[-1] for p in files}
        found += [f'"names" in {PATH} lists {n}, but there is no such workflow file' for n in names if n not in file_names]
        found += duplicates(names, files)
        found += [x for p, text in files.items() for x in problems(p, text, groups, names.get(p.rsplit("/", 1)[-1]))]
        if found:
            return Result(self.id, Status.FAIL, tuple(found), f"{len(files)} workflow files")
        return Result(self.id, Status.PASS, evidence=f"{len(files)} workflow files named <Group>: <What> or as in names")


CHECKS = [WorkflowNames()]
