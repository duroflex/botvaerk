"""Nothing unexpected at the repo root: a file or directory there must be on the project's allowlist.

The list is `.botvaerk/root-files.json`, `{"allow": ["README.md", "src", ...], "block_blanket_staging": false}`, read
from the trusted root, so a PR cannot widen its own list; without the file the check SKIPs (opt-in). It judges the root
entries of the files the change adds or edits, so list what is already at the root when you opt in. The same file drives
the `botvaerk-guard` hook, which reads `block_blanket_staging`.
"""
from .. import strict_json
from ..api import Result, Status

PATH = ".botvaerk/root-files.json"
KEYS = {"allow", "block_blanket_staging"}


def parse(text):
    """The set of allowed root names, or None when the file is not the documented shape."""
    try:
        data = strict_json.loads(text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or set(data) - KEYS or not isinstance(data.get("block_blanket_staging", False), bool):
        return None
    allow = data.get("allow")
    if not isinstance(allow, list) or not all(isinstance(a, str) and a and "/" not in a for a in allow):
        return None
    return set(allow)


class RootFiles:
    id = "build.root-files"
    stage = "build"
    owner = "developer"
    events = frozenset({"pr", "local"})
    requires = frozenset({"changed_files", "tree"})

    def run(self, ctx):
        text = getattr(ctx, "trusted_read", ctx.read)(PATH)
        if text is None:
            return Result(self.id, Status.SKIP, (f"no {PATH} at the base: this project has not opted in",))
        allow = parse(text)
        if allow is None:
            return Result(self.id, Status.FAIL,
                          (f'{PATH} must be {{"allow": ["<root name>", ...], "block_blanket_staging": true|false}}',), PATH)
        present = set(ctx.tree or [])  # a changed file that is not in the tree was deleted: removing is always fine
        new = sorted({f.split("/", 1)[0] for f in ctx.changed_files if f in present} - allow)
        if new:
            return Result(self.id, Status.FAIL, tuple(
                f"'{n}' at the repo root is not on the allowlist; move or remove it, or add it to {PATH} "
                "in its own PR first" for n in new), f"{len(ctx.changed_files)} changed files")
        return Result(self.id, Status.PASS, evidence=f"{len(ctx.changed_files)} changed files, no unlisted root entry")


CHECKS = [RootFiles()]
