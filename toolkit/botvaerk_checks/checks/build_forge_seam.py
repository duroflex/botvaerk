"""Only `toolkit/botvaerk_forge/` may talk to the code host directly (ADR 0285).

A Python module outside that package FAILS when it imports `gh_rest` (also `botvaerk_gate.gh_rest`), runs the `gh` CLI
(a list or tuple starting with "gh", or "gh" as a keyword or default value) or has a string containing the GitHub API host.
Docstrings, tests (`tests/` folders, `test_*.py`) and workflows are not looked at.
Today's offenders are listed in `.botvaerk/forge-seam-allowlist.json` (a JSON list of paths). The list only shrinks:
a path that no longer offends is stale and FAILS until it is removed. Read from the PR head, so a migrating PR removes its own line.
Stdlib `ast` only; no network.
"""
import ast
import json
import posixpath

from ..api import Result, Status

FORGE_DIR = "toolkit/botvaerk_forge/"
ALLOWLIST = ".botvaerk/forge-seam-allowlist.json"
HOST = "api" + ".github.com"  # built in two parts so this file does not offend itself


def in_scope(path):
    name = posixpath.basename(path)
    return (path.endswith(".py") and not path.startswith(FORGE_DIR)
            and "tests" not in path.split("/")[:-1] and not name.startswith("test_"))


def _docstrings(tree):
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                ids.add(id(first.value))
    return ids


def _is_gh(node):
    return isinstance(node, ast.Constant) and node.value == "gh"


def reasons(source):
    """Sorted, short reasons why `source` talks to the forge directly (empty: it does not). Unparseable source: none."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    docs, found = _docstrings(tree), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(a.name.split(".")[-1] == "gh_rest" for a in node.names):
            found.add("imports gh_rest")
        elif isinstance(node, ast.ImportFrom) and (
                (node.module or "").split(".")[-1] == "gh_rest" or any(a.name == "gh_rest" for a in node.names)):
            found.add("imports gh_rest")
        elif isinstance(node, (ast.List, ast.Tuple)) and len(node.elts) > 1 and _is_gh(node.elts[0]):
            found.add("calls the gh CLI")
        elif isinstance(node, ast.keyword) and _is_gh(node.value):
            found.add("calls the gh CLI")
        elif isinstance(node, ast.arguments) and any(_is_gh(d) for d in node.defaults + node.kw_defaults if d):
            found.add("calls the gh CLI")
        elif (isinstance(node, ast.Constant) and isinstance(node.value, str) and HOST in node.value
              and id(node) not in docs):
            found.add(f"contains {HOST}")
    return sorted(found)


def _load_allowlist(text):
    if text is None:
        return [], None
    try:
        data = json.loads(text)
    except ValueError as e:
        return [], f"{ALLOWLIST} is not valid JSON ({e})"
    if not isinstance(data, list) or not all(isinstance(p, str) for p in data):
        return [], f"{ALLOWLIST} must be a JSON list of repo paths"
    return data, None


class ForgeSeam:
    id = "build.forge-seam"
    stage = "build"
    owner = "architect"
    events = frozenset({"pr", "local"})
    requires = frozenset({"tree"})

    def run(self, ctx):
        tree = list(ctx.tree or [])
        if not tree:
            return Result(self.id, Status.SKIP, ("The repository tree is empty or unavailable, so there is nothing to scan.",))
        allowed, err = _load_allowlist(ctx.read(ALLOWLIST))
        if err:
            return Result(self.id, Status.FAIL, (err,))
        offenders = {}
        for path in tree:
            if in_scope(path):
                why = reasons(ctx.read(path) or "")
                if why:
                    offenders[path] = why
        errs = [f"{p} {', '.join(w)} outside {FORGE_DIR}; go through the Forge interface (ADR 0285), "
                f"or, for a module that already did this, it is not on {ALLOWLIST}"
                for p, w in sorted(offenders.items()) if p not in allowed]
        errs += [f"{p} is on {ALLOWLIST} but no longer talks to the forge directly (or is gone); remove the line, the list only shrinks"
                 for p in sorted(set(allowed)) if p not in offenders]
        errs += [f"{p} is listed twice in {ALLOWLIST}" for p in sorted({p for p in allowed if allowed.count(p) > 1})]
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs),
                      f"{len(offenders)} direct forge users, {len(set(allowed))} allowlisted")


CHECKS = [ForgeSeam()]
