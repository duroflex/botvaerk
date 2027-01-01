"""Only `toolkit/botvaerk_forge/` and the guard's one host file may talk to the code host directly (ADR 0285).

A Python module outside that package FAILS when it imports `gh_rest` (also `botvaerk_gate.gh_rest`), imports or names as an attribute
a module that is the plug-in's own (INTERNALS) or loads one by its file path, has a string that looks like a GitHub REST path
(`repos/...`, `orgs/...`, `{repo}/issues`), runs the `gh` CLI
(a list or tuple starting with "gh", "gh" as a keyword or default value, or a shell string such as "gh pr list" or
"x | gh api"), imports it by string (import_module, __import__, spec_from_file_location) or has a string containing the GitHub API host.
Docstrings, tests (`tests/` folders, `test_*.py`) and workflows are not looked at.
Today's offenders are listed in `.botvaerk/forge-seam-allowlist.json`: a JSON object, path -> reason (why it still talks to the
forge directly, at least 10 characters). A missing or short reason, a path listed twice or another JSON shape FAILS. The list only
shrinks: a path that no longer offends is stale and FAILS until it is removed. Read from the PR head, so a migrating PR removes its
own line. See docs/forge-seam.md.
Stdlib `ast` only; no network.
"""
import ast
import json
import posixpath
import re

from ..api import Result, Status

FORGE_DIR = "toolkit/botvaerk_forge/"
# the one plug-in file outside it: the installed pre-push hook cannot import the package (docs/forge-seam.md)
GUARD_FILE = "plugins/botvaerk-guard/hooks/forge_github.py"
# modules of the plug-in that only the plug-in imports; `botvaerk_forge` itself, `base` and `fake` are for everyone
INTERNALS = ("client", "github", "app_token")
MIN_REASON = 10
ALLOWLIST = ".botvaerk/forge-seam-allowlist.json"
# a line for one of these is unnecessary, not wrong: the guard's plug-in file, and a file that only the next, stricter
# engine flags, so that the change bringing it in can list it while this engine judges it (CI runs the base's engine)
NEVER_STALE = (GUARD_FILE, "scripts/flow_report.py")
HOST = "api" + ".github.com"  # built in two parts so this file does not offend itself


# a shell string running gh: starts with it, or follows a pipe, && or ;. Built from fragments so this file does not offend itself.
_GH = "g" + "h"
SHELL_GH = re.compile(rf"^\s*{_GH}\s+\w|(\||&&|;)\s*{_GH}\s")
_REST = _GH + "_rest"
_IMPORT_FUNCS = ("import_module", "__import__")
_LOAD_BY_PATH = ("spec_from_file_location", "SourceFileLoader", "run_path")
_INNER_FILE = re.compile(rf"botvaerk_forge\W+({'|'.join(INTERNALS)})\b")
# The text of a string from its start (a value put into an f-string shows as "{name}"). Web addresses and prose do not match.
_LEAF = "issues|pulls|commits|git|actions|contents|compare|branches|releases|labels|rules|merges"
REST_PATH = re.compile(rf"^\s*(\{{[^}}]*\}})?/?(repos|orgs)/(\{{|\w|$)|^\s*/?\{{[^}}]*repo[^}}]*\}}/({_LEAF})\b")


def _callee(call):
    f = call.func
    return f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""


def _str_args(call, n):
    return [a.value for a in call.args[:n] if isinstance(a, ast.Constant) and isinstance(a.value, str)]


def in_scope(path):
    name = posixpath.basename(path)
    return (path.endswith(".py") and not path.startswith(FORGE_DIR) and path != GUARD_FILE
            and "tests" not in path.split("/")[:-1] and not name.startswith("test_"))


def _docstrings(tree):
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                ids.add(id(first.value))
    return ids


def _imported(node):
    """The names of the modules an import statement or an import by string may load."""
    if isinstance(node, ast.Import):
        return [a.name for a in node.names]
    if isinstance(node, ast.ImportFrom):
        return [node.module or ""] + [f"{node.module}.{a.name}" for a in node.names]
    if isinstance(node, ast.Call) and _callee(node) in _IMPORT_FUNCS:
        return _str_args(node, 1)
    return []


def _text(node):
    """The text of a string constant or f-string, else None; each value put into an f-string is written as "{source}"."""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else "{" + ast.unparse(v.value) + "}" for v in node.values)
    return None


def _dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    return [node.id, *reversed(parts)] if isinstance(node, ast.Name) else []


def _is_gh(node):
    return isinstance(node, ast.Constant) and node.value == "gh"


def reasons(source):
    """Sorted, short reasons why `source` talks to the forge directly (empty: it does not). Unparseable source: none."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    docs, found = _docstrings(tree), set()
    package = {"botvaerk_forge"} | {a.asname for n in ast.walk(tree) if isinstance(n, ast.Import)
                                    for a in n.names if a.name == "botvaerk_forge" and a.asname}
    # the pieces of an f-string are judged as one string; `package` holds the names that stand for botvaerk_forge
    pieces = {id(v) for n in ast.walk(tree) if isinstance(n, ast.JoinedStr) for v in n.values}
    for node in ast.walk(tree):
        parts = _dotted(node) if isinstance(node, ast.Attribute) else []
        if len(parts) > 1 and parts[0] in package and parts[1] in INTERNALS:
            found.add(f"uses botvaerk_forge.{parts[1]}")
        if isinstance(node, ast.Call) and _callee(node) in _LOAD_BY_PATH:
            given = "/".join(t for a in [*node.args, *(k.value for k in node.keywords)] for n in ast.walk(a)
                             if (t := _text(n)) is not None)
            if inner := _INNER_FILE.search(given):
                found.add(f"loads botvaerk_forge.{inner[1]} by file path")
        text = None if id(node) in docs or id(node) in pieces else _text(node)
        if text is not None and REST_PATH.search(text):
            found.add("contains a GitHub API path")
        for parts in (name.split(".") for name in _imported(node)):
            if parts[0] == "botvaerk_forge" and len(parts) > 1 and parts[1] in INTERNALS:
                found.add(f"imports botvaerk_forge.{parts[1]}")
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
        elif isinstance(node, ast.Call) and (
                (_callee(node) in _IMPORT_FUNCS and any(_REST in a for a in _str_args(node, 1)))
                or (_callee(node) == "spec_from_file_location" and any(_REST in a for a in _str_args(node, 2)))):
            found.add(f"imports {_REST} by string")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            if HOST in node.value:
                found.add(f"contains {HOST}")
            if SHELL_GH.search(node.value):
                found.add("runs gh as a shell string")
    return sorted(found)


class _Object(list):
    """The (key, value) pairs of a JSON object, so a repeated key stays visible."""


def _load_allowlist(text):
    """(pairs of path and reason, error). No file: nothing is allowed."""
    if text is None:
        return [], None
    try:
        data = json.loads(text, object_pairs_hook=_Object)
    except ValueError as e:
        return [], f"{ALLOWLIST} is not valid JSON ({e})"
    if not isinstance(data, _Object):
        return [], f"{ALLOWLIST} must be a JSON object: repo path -> reason it talks to the forge directly"
    return list(data), None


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
        entries, err = _load_allowlist(ctx.read(ALLOWLIST))
        allowed = [p for p, _ in entries]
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
                 for p in sorted(set(allowed)) if p not in offenders
                 and p not in NEVER_STALE]
        errs += [f"{p} on {ALLOWLIST} needs a reason of at least {MIN_REASON} characters"
                 for p, why in entries if not isinstance(why, str) or len(why.strip()) < MIN_REASON]
        errs += [f"{p} is listed twice in {ALLOWLIST}" for p in sorted({p for p in allowed if allowed.count(p) > 1})]
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs),
                      f"{len(offenders)} direct forge users, {len(set(allowed))} allowlisted")


CHECKS = [ForgeSeam()]
