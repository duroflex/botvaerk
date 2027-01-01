"""Only `toolkit/botvaerk_forge/` and the guard's one host file may talk to the code host directly (ADR 0285).

A Python module outside that package FAILS when it imports `gh_rest` (also `botvaerk_gate.gh_rest`), imports or names as an attribute
a module that is the plug-in's own (INTERNALS) or loads one by its file path, has a string that looks like a GitHub REST path
(`repos/...`, `orgs/...`, `{repo}/issues`), runs the `gh` CLI (a list or tuple starting with "gh", "gh" as a keyword or default value, or a shell string such as "gh pr list" or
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
WORDS_ALLOWLIST = ".botvaerk/forge-words-allowlist.json"   # a list of its own: only the `core_words` rule reads it
ALLOWLIST = ".botvaerk/forge-seam-allowlist.json"
# a line for one of these is unnecessary, not wrong: the guard's plug-in file
NEVER_STALE = (GUARD_FILE,)
# what the host is called; built from pieces so this file does not offend itself
_HUB = "git" + "hub"
HOST = f"api.{_HUB}.com"
WORDS = re.compile(rf"{_HUB.upper()}_|(?i:{_HUB}\.com|api\.{_HUB})|::(error|warning|notice|add-mask|group|debug|set-output)\b")
OWN_DOCS = re.compile(rf"https://{_HUB}\.com/duroflex/botvaerk/(blob|tree|issues|pull)/[\w./#-]*")
HELP_ARGS = ("help", "description", "epilog")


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


def _is_gh(node):
    return isinstance(node, ast.Constant) and node.value == "gh"


def _on_one_host(tree):
    """True when the file holds checks and every one says which host it is for (`forge = "github"`)."""
    marks = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            body = {t.id: a.value for a in node.body if isinstance(a, ast.Assign) for t in a.targets if isinstance(t, ast.Name)}
            if "id" in body:
                marks.append(isinstance(body.get("forge"), ast.Constant) and body["forge"].value == "github")
    return bool(marks) and all(marks)


def _names(node):
    """The identifiers a node introduces or uses."""
    if isinstance(node, ast.alias):
        return [node.name, node.asname or ""]
    found = (getattr(node, f, None) for f in ("id", "attr", "arg", "name", "module"))
    return [x for x in found if isinstance(x, str)]


def words(source):
    """The host names `source` uses in code (`core_words`): in strings and identifiers. Docstrings, comments, help
    texts and links to Botvaerk's own pages are not judged. A file of GitHub-only checks is not judged at all."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    if _on_one_host(tree):
        return []
    skipped = _docstrings(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg in HELP_ARGS:
            skipped |= {id(n) for n in ast.walk(node.value)}
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)) and id(node) not in skipped:
            value = node.value.decode("utf-8", "replace") if isinstance(node.value, bytes) else node.value
            texts = [OWN_DOCS.sub("", value.replace("\\", ""))]   # a pattern writes the dot as "\."
        else:
            texts = _names(node)
        found.update(m.group(0) for t in texts for m in WORDS.finditer(t))
    return sorted(found)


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
        parts = ast.unparse(node).split(".") if isinstance(node, ast.Attribute) else []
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


def _load_allowlist(text, name=ALLOWLIST):
    """(pairs of path and reason, error). No file: nothing is allowed."""
    if text is None:
        return [], None
    try:
        data = json.loads(text, object_pairs_hook=_Object)
    except ValueError as e:
        return [], f"{name} is not valid JSON ({e})"
    if not isinstance(data, _Object):
        return [], f"{name} must be a JSON object: repo path -> reason it talks to the forge directly"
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
        core_words = ctx.config.params(self.id).get("core_words", False)
        if not isinstance(core_words, bool):
            return Result(self.id, Status.FAIL, (f"config error: param 'core_words' of {self.id} must be true or false",))
        sources = {path: ctx.read(path) or "" for path in tree if in_scope(path)}
        offenders = {p: w for p, s in sources.items() if (w := reasons(s))}
        errs = _judge(ctx, ALLOWLIST, offenders, "talks to the forge directly",
                      f"outside {FORGE_DIR}; go through the Forge interface (ADR 0285)", NEVER_STALE)
        listed = {p for p, _ in _load_allowlist(ctx.read(ALLOWLIST))[0]}
        evidence = f"{len(offenders)} direct forge users, {len(listed)} allowlisted"
        if core_words:
            named = {p: [f"uses {', '.join(w)}"] for p, s in sources.items() if (w := words(s))}
            errs += _judge(ctx, WORDS_ALLOWLIST, named, "names the host in code",
                           f"in core code; ask the plug-in (botvaerk_forge, botvaerk_forge.ci) instead")
            evidence += f", {len(named)} files naming the host"
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs), evidence)


def _judge(ctx, allowlist, offenders, does, advice, never_stale=()):
    """The findings of one rule against its allowlist."""
    entries, err = _load_allowlist(ctx.read(allowlist), allowlist)
    if err:
        return [err]
    allowed = [p for p, _ in entries]
    errs = [f"{p} {', '.join(w)} {advice}, or, for a module that already did this, it is not on {allowlist}"
            for p, w in sorted(offenders.items()) if p not in allowed]
    errs += [f"{p} is on {allowlist} but no longer {does} (or is gone); remove the line, the list only shrinks"
             for p in sorted(set(allowed)) if p not in offenders and p not in never_stale]
    errs += [f"{p} on {allowlist} needs a reason of at least {MIN_REASON} characters"
             for p, why in entries if not isinstance(why, str) or len(why.strip()) < MIN_REASON]
    errs += [f"{p} is listed twice in {allowlist}" for p in sorted({p for p in allowed if allowed.count(p) > 1})]
    return errs


CHECKS = [ForgeSeam()]
