"""Remote actions in changed workflow files and local composite actions are pinned to a full 40-hex commit SHA."""
import fnmatch
import re

from ..api import Result, Status
from ..lib import codeowners as co

USES = re.compile(r"""^\s*(?:-\s*)?(?:\{\s*(?:[^{}]*,\s*)?)?uses:\s*['"]?([^\s'"#,}]+)""")
SHA = re.compile(r"^[0-9a-f]{40}$")


def is_workflow(path):
    return any(fnmatch.fnmatchcase(path, g) for g in (
        ".github/workflows/*.yml", ".github/workflows/*.yaml",
        ".github/actions/*/action.yml", ".github/actions/*/action.yaml"))


def present_files(ctx):
    """The changed paths that are there at the head: neither a deleted file nor the old name of a renamed one."""
    changes = getattr(ctx, "pr_file_changes", None)
    tree = set(getattr(ctx, "tree", None) or [])
    if changes:   # a path the host calls removed but the head still holds is judged as always
        held = {c["filename"] for c in changes if c.get("status") == "removed"} & tree
        return sorted(held.union(co.touched_paths(changes, ctx.changed_files)))
    paths = co.touched_paths(changes, ctx.changed_files)   # a local run has no statuses and lists deletions too
    return [p for p in paths if not tree or p in tree or ctx.read(p) is not None]


class ActionsPinned:
    id = "build.actions-pinned"
    forge = "github"
    stage = "build"
    owner = "sre"
    events = frozenset({"pr", "local"})
    requires = frozenset({"changed_files"})

    def run(self, ctx):
        files = [p for p in present_files(ctx) if is_workflow(p)]
        if not files:
            return Result(self.id, Status.SKIP, ("no workflow files changed",))
        errs = []
        for path in files:
            text = ctx.read(path)
            if text is None:
                errs.append(f"{path} changed but cannot be read; make it readable so its actions can be checked")
                continue
            for n, line in enumerate(text.splitlines(), 1):
                m = USES.match(line)
                if not m:
                    continue
                ref = m.group(1)
                if ref.startswith("./") or ref.startswith("docker://"):
                    continue
                if not SHA.match(ref.rpartition("@")[2]) or "@" not in ref:
                    errs.append(f"{path}:{n} uses '{ref}'; pin it to a 40-character commit SHA")
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs), f"{len(files)} workflow files")


CHECKS = [ActionsPinned()]
