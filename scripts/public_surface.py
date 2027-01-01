#!/usr/bin/env python3
"""What projects rely on, in one file: toolkit/surface.json. A change that removes or changes something in it is breaking.

Usage: python3 scripts/public_surface.py [--write | --against <ref or surface.json>] [--root DIR]
  (none)    fail when toolkit/surface.json is out of date
  --write   write it
  --against list what is broken and what is new; also fails when the file is out of date, and when something is broken
            and no changelog fragment added since the ref has a bullet that starts with **Breaking**. A ref without surface.json passes.
Everything is read from files and no code of the tree is run, so an old tree (a git commit) can be read too.
Exit 0 = pass, 1 = fail."""
import argparse
import ast
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "toolkit"))
from botvaerk_checks.lib import rules  # noqa: E402
from botvaerk_forge import ci  # noqa: E402

FILE = "toolkit/surface.json"
GUARD = "plugins/botvaerk-guard/hooks/"
# config keys that a module other than the engine's config.py reads: {key: the file that reads it}
OTHER_CONFIG = {"merge_gate": "toolkit/botvaerk_gate/merge_gate.py", "qa_bases": "toolkit/botvaerk_gate/merge_gate.py",
                "release_report": "toolkit/botvaerk_release/config.py", "toolkit_path": GUARD + "git_guard.py",
                "skip_on_draft": "toolkit/botvaerk_checks/config.py"}
UNDER = {"qa_bases": "merge_gate.", "skip_on_draft": "params.<check id>."}
LEVELS = {"none": 0, "read": 1, "write": 2}   # of a workflow permission
MAINTAINERS = r"docs/(adr/|contributing\.md|scripts-audit\.md|proof\.md|forge-seam\.md)"
# modules that read the params of a check they do not define
PARAMS_OF = {"toolkit/botvaerk_checks/lib/qa_tier.py": "validate.qa-tier"}


class Tree:
    """The files of a folder, or of a git commit of the repository in that folder."""

    def __init__(self, root, ref=None):
        self.root, self.ref, self._trees = root, ref, {}
        if ref:
            self.paths = set(git(root, "ls-tree", "-r", "-z", "--name-only", ref).split("\0")) - {""}
        else:
            self.paths = {os.path.relpath(os.path.join(top, n), root).replace(os.sep, "/")
                          for top, dirs, names in os.walk(root) for n in names
                          if not {".git", "__pycache__"} & set(os.path.relpath(top, root).split(os.sep))}

    def read(self, path):
        if path not in self.paths:
            return None
        if self.ref:
            return git(self.root, "show", f"{self.ref}:{path}")
        with open(os.path.join(self.root, path), encoding="utf-8") as f:
            return f.read()

    def under(self, pattern):
        return sorted(p for p in self.paths if re.fullmatch(pattern, p))

    def module(self, path):
        if path not in self._trees:
            text = self.read(path)
            self._trees[path] = ast.parse(text) if text is not None else None
        return self._trees[path]


def breaking_lines(text):
    """The lines that mark a break: a bullet (or the text itself) that starts with **Breaking**, outside comments."""
    text = re.sub(r"<!--.*?(?:-->|\Z)", "", text, flags=re.S).strip()
    return [m[0] for m in re.finditer(r"(?:\A|^[ \t]*[-*][ \t]+)\*\*Breaking\b.*", text, re.M)]


def git(root, *args):
    r = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise ValueError(f"git {' '.join(args[:2])} failed: {r.stderr.strip()[:200]}")
    return r.stdout


def constant(tree, path, node, names=()):
    """The value of an expression in the module `path`: a literal, or a constant there or in a module it imports.
    What cannot be told comes back as its source text."""
    try:
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") in ("frozenset", "set", "tuple", "list", "sorted"):
            node = node.args[0]
        value = ast.literal_eval(node)
        return sorted(value) if isinstance(value, (set, frozenset)) else list(value) if isinstance(value, tuple) else value
    except (ValueError, IndexError):
        if isinstance(node, ast.Dict):
            return sorted(str(constant(tree, path, k, names)) for k in node.keys if k)
    name, module = (node.id, path) if isinstance(node, ast.Name) else (None, None)
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        name, module = node.attr, imports(tree, path).get(node.value.id)
    body = tree.module(module).body if module and tree.module(module) else []
    for statement in body:
        if isinstance(statement, ast.Assign) and any(getattr(t, "id", None) == name for t in statement.targets) \
                and (module, name) not in names:
            return constant(tree, module, statement.value, (*names, (module, name)))
    if isinstance(node, ast.Name) and name in imports(tree, path):
        return constant(tree, imports(tree, path)[name], ast.Name(id=name), names)
    return ast.unparse(node)


def imports(tree, path):
    """{local name: path of the module it comes from} for the imports of the toolkit's own modules."""
    out = {}
    for node in ast.walk(tree.module(path)):
        if not isinstance(node, ast.ImportFrom):
            continue
        parts = path.split("/")[:-node.level] if node.level else ["toolkit"]
        base = "/".join(parts + (node.module.split(".") if node.module else []))
        for alias in node.names:
            for found in (f"{base}/{alias.name}.py", f"{base}.py", f"{base}/__init__.py"):
                if found in tree.paths:
                    out[alias.asname or alias.name] = found
                    break
    return out


class _Parsers:
    """Follows the argparse calls of one module; `found` gets a key per command and per option."""

    def __init__(self, tree, path, found):
        self.tree, self.path, self.found = tree, path, found

    def module(self):
        node = self.tree.module(self.path)
        for scope in [node, *(n for n in ast.walk(node) if isinstance(n, ast.FunctionDef))]:
            self.block(scope.body, {})

    def block(self, statements, env):
        for s in statements:
            if isinstance(s, (ast.FunctionDef, ast.ClassDef)):
                continue
            if isinstance(s, ast.For) and isinstance(s.target, ast.Name):
                values = constant(self.tree, self.path, s.iter)
                for value in values if isinstance(values, list) else [None]:
                    env[s.target.id] = value
                    self.block(s.body, env)
            elif isinstance(s, ast.If):
                t = s.test
                if isinstance(t, ast.Compare) and isinstance(t.left, ast.Name) and isinstance(env.get(t.left.id), str) \
                        and isinstance(t.ops[0], ast.Eq):
                    self.block(s.body if env[t.left.id] == constant(self.tree, self.path, t.comparators[0]) else s.orelse, env)
                else:
                    self.block(s.body + s.orelse, env)
            elif isinstance(s, (ast.Try, ast.With)):
                self.block(s.body, env)
            elif isinstance(s, ast.Assign) and isinstance(s.targets[0], ast.Name):
                env[s.targets[0].id] = self.value(s.value, env)
            elif isinstance(s, (ast.Expr, ast.Return)) and s.value is not None:
                self.value(s.value, env)

    def value(self, node, env):
        """("parser"|"sub", command words) for an expression that is a parser or its sub commands, else None."""
        if isinstance(node, ast.Name):
            return env.get(node.id)
        if not isinstance(node, ast.Call):
            return None
        keywords = {k.arg: constant(self.tree, self.path, k.value) for k in node.keywords if k.arg}
        words = [constant(self.tree, self.path, a) if not (isinstance(a, ast.Name) and a.id in env) else env[a.id]
                 for a in node.args]
        f = node.func
        if getattr(f, "attr", getattr(f, "id", "")) == "ArgumentParser":
            name = keywords.get("prog") or self.path[len("toolkit/"):-len(".py")].replace("/", ".").replace(".__main__", "")
            name = self.path if self.path.startswith("scripts/") else name.removesuffix(".py")
            self.found[f"command {name}"] = {}
            return "parser", name
        target = self.value(f.value, env) if isinstance(f, ast.Attribute) else None
        if target:
            kind, name = target
            if f.attr == "add_subparsers":
                return "sub", name
            if f.attr == "add_parser" and kind == "sub" and words:
                self.found[f"command {name} {words[0]}"] = {}
                return "parser", f"{name} {words[0]}"
            if f.attr in ("add_argument_group", "add_mutually_exclusive_group"):
                return target
            if f.attr == "add_argument" and words:
                self.option(name, words, keywords)
            return None
        parsers = [(i, v) for i, v in enumerate(self.value(a, env) for a in node.args) if v]
        if parsers:
            self.follow(f, parsers)
        return None

    def follow(self, f, parsers):
        """A function, here or in an imported module, that is handed a parser."""
        path, name = self.path, getattr(f, "id", None)
        if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
            path, name = imports(self.tree, path).get(f.value.id), f.attr
        for node in self.tree.module(path).body if path and self.tree.module(path) else []:
            if isinstance(node, ast.FunctionDef) and node.name == name:
                _Parsers(self.tree, path, self.found).block(node.body, {node.args.args[i].arg: v for i, v in parsers})

    def option(self, command, flags, keywords):
        positional = not str(flags[0]).startswith("-")
        required = keywords.get("nargs") not in ("?", "*") if positional else bool(keywords.get("required"))
        entry = {"required": required, **{k: keywords[k] for k in ("action", "choices", "default", "nargs") if k in keywords}}
        self.found[f"command {command} option {'/'.join(map(str, flags))}"] = entry


def scripts(tree, found):
    """The scripts/*.py that docs, examples, skills and reusable workflows tell a project to run or copy, with their
    options. Records of decisions and the notes for who works on Botværk itself do not count."""
    told = tree.under(r"(docs|examples|plugins/[^/]+/skills)/.+|\.github/workflows/reusable-[^/]+")
    named = {name for path in told if not re.match(MAINTAINERS, path)
             for name in re.findall(r"\bscripts/[\w-]+\.py\b", tree.read(path))}
    for path in sorted(named & tree.paths):
        if not re.search(r"^import unittest", tree.read(path), re.M):
            found[f"command {path}"] = {}
            _Parsers(tree, path, found).module()


def commands(tree, found):
    for path in tree.under(r"toolkit/botvaerk_[^/]*(\.py|/([^/]+/)*[^/_][^/]*\.py|/__main__\.py)"):
        if path.endswith("/__main__.py") and path.count("/") == 2:
            found[f"command {path.split('/')[1]}"] = {}
        if "ArgumentParser" in tree.read(path):
            _Parsers(tree, path, found).module()


def param_reads(tree, path, own):
    """(check id, key) for each params key the module reads: `<x>.config.params(id).get("k")` or ["k"], the same through
    a name or the function argument `params`, and a helper handed (params, "k"). A key read in another way is not seen."""
    names = {"params": own}

    def check_of(node):
        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "params" and node.args:
            arg = node.args[0]
            return own if ast.unparse(arg) == "self.id" else constant(tree, path, arg)
        return names.get(node.id) if isinstance(node, ast.Name) else None

    loops = {}
    nodes = list(ast.walk(tree.module(path)))
    for node in nodes:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and check_of(node.value):
            names[node.targets[0].id] = check_of(node.value)
        if isinstance(node, (ast.For, ast.comprehension)) and isinstance(node.target, ast.Name):
            loops[node.target.id] = constant(tree, path, node.iter)
    for node in nodes:
        check, key = None, None
        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "get" and node.args:
            check, key = check_of(node.func.value), node.args[0]
        elif isinstance(node, ast.Subscript):
            check, key = check_of(node.value), node.slice
        elif isinstance(node, ast.Call):   # a helper handed (params, "key"), such as str_list of lib/params.py
            for first, second in zip(node.args, node.args[1:]):
                if check_of(first) and isinstance(second, ast.Constant):
                    check, key = check_of(first), second
        if check and key is not None:
            values = loops.get(getattr(key, "id", None)) or [getattr(key, "value", None)]
            if isinstance(key, ast.Name) and key.id not in loops:
                value = constant(tree, path, key)
                values = [value] if value != key.id else []
            for value in values if isinstance(values, list) else []:
                if isinstance(value, str) and re.fullmatch(r"[a-z][a-z0-9_]*", value):
                    yield check, value


def checks(tree, found):
    for path in tree.under(r"toolkit/botvaerk_checks/.+\.py"):
        own = PARAMS_OF.get(path)
        if path.startswith("toolkit/botvaerk_checks/checks/"):
            for node in tree.module(path).body:
                if not isinstance(node, ast.ClassDef):
                    continue
                attrs = {s.targets[0].id: s.value for s in node.body
                         if isinstance(s, ast.Assign) and isinstance(s.targets[0], ast.Name)}
                if "id" in attrs and "events" in attrs:
                    own = constant(tree, path, attrs["id"])
                    found[f"check {own}"] = {"events": constant(tree, path, attrs["events"])}
        for check, key in param_reads(tree, path, own):
            found[f"check {check} param {key}"] = {}


def workflows(tree, found):
    for path in tree.under(r"\.github/workflows/[^/]+\.ya?ml"):
        text = tree.read(path)
        if "workflow_call" not in text:
            continue
        doc = rules.load_workflow(text)
        triggers = doc.get("on")
        if not isinstance(triggers, dict) or "workflow_call" not in triggers:
            continue
        key = f"workflow {path.rsplit('/', 1)[-1]}"
        found[key] = {}
        call = triggers["workflow_call"] or {}
        for name, spec in (call.get("inputs") or {}).items():
            found[f"{key} input {name}"] = {"required": (spec or {}).get("required") == "true",
                                            **{k: spec[k] for k in ("default", "type") if spec and k in spec}}
        for name, spec in (call.get("secrets") or {}).items():
            found[f"{key} secret {name}"] = {"required": (spec or {}).get("required") == "true"}
        for name in call.get("outputs") or {}:
            found[f"{key} output {name}"] = {}
        jobs = doc.get("jobs") or {}
        for job_id, job in jobs.items():
            found[f"{key} job {job_id}"] = {"name": job.get("name") or job_id}
        levels = {}   # the most any job asks for, which is what a caller has to grant
        for granted in (doc, *jobs.values()):
            allowed = granted.get("permissions")
            for scope, level in allowed.items() if isinstance(allowed, dict) else ():
                levels[scope] = max(levels.get(scope, "none"), level, key=lambda x: LEVELS.get(x, 2))
        for scope, level in levels.items():
            found[f"{key} permission {scope}"] = {"level": level}


def collect(tree):
    """{entry: what is fixed about it}."""
    found = {}
    workflows(tree, found)
    checks(tree, found)
    commands(tree, found)
    scripts(tree, found)
    for path in tree.under(r"examples/.+"):
        calls = re.findall(r"^\s*uses:\s*[\w.-]+/botvaerk/\.github/workflows/([\w.-]+)@", tree.read(path), re.M) \
            if path.endswith((".yml", ".yaml")) else []
        found[f"example {path}"] = {"calls": sorted(set(calls))} if calls else {}
    config = "toolkit/botvaerk_checks/config.py"
    if tree.module(config):
        for node in tree.module(config).body:
            if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "KEYS":
                for element in node.value.elts:
                    found[f"config {constant(tree, config, element)}"] = {}
    for key, path in OTHER_CONFIG.items():
        if f'"{key}"' in (tree.read(path) or ""):
            found[f"config {UNDER.get(key, '')}{key}"] = {}
    defaults = "toolkit/botvaerk_release/config.py"
    if tree.module(defaults):
        for key in constant_dict(tree, defaults, "DEFAULTS"):
            found[f"config release_report.{key}"] = {}
    if tree.module(GUARD + "git_guard.py"):
        for key, value in constant_dict(tree, GUARD + "git_guard.py", "DEFAULTS").items():
            found[f"guard config {key}"] = {"default": value}
    for key, path in (("allow", "prepush.py"), ("block_blanket_staging", "prepush.py"), ("private_repos", "content_guard.py")):
        if f'"{key}"' in (tree.read(GUARD + path) or ""):
            found[f"guard {'private sources' if key == 'private_repos' else 'root-files'} key {key}"] = {}
    for label in json.loads(tree.read(".botvaerk/labels.json") or "[]"):
        found[f"label {label['name']}"] = {"prefix": bool(label.get("prefix"))}
    for path in tree.under(r"plugins/[^/]+/(skills/[^/]+/SKILL\.md|commands/[^/]+\.md)"):
        _, plugin, kind, name = path.split("/")[:4]
        found[f"{'skill' if kind == 'skills' else 'plugin command'} {plugin}:{name.removesuffix('.md')}"] = {}
    return found


def constant_dict(tree, path, name):
    """The module's dict `name`; a value that is no literal comes back as its source text."""
    for node in tree.module(path).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == name and isinstance(node.value, ast.Dict):
            return {constant(tree, path, k): constant(tree, path, v) for k, v in zip(node.value.keys, node.value.values)}
    return {}


def render(surface):
    lines = [f"{json.dumps(k)}: {json.dumps(v, sort_keys=True)}" for k, v in sorted(surface.items())]
    return "{\n" + ",\n".join(lines) + "\n}\n"


def parent(key):
    return re.split(r" (?:input|secret|output|job|permission|option|param) ", key)[0]


def compare(old, new):
    """(broken, added): sentences. Broken is what a project that worked with `old` may fail on with `new`."""
    broken, added = [], []
    for key in sorted(old.keys() - new.keys()):
        if " permission " not in key and (parent(key) == key or parent(key) in new):
            broken.append(f"removed or renamed: {key}")
    for key in sorted(new.keys() - old.keys()):
        known = parent(key) != key and parent(key) in old
        if known and new[key].get("required"):
            broken.append(f"new and required: {key}")
        elif known and " permission " in key:
            broken.append(f"callers must now grant this: {key}")
        else:
            added.append(f"added: {key}")
    for key in sorted(old.keys() & new.keys()):
        a, b = old[key], new[key]
        for field in sorted(a.keys() | b.keys()):
            x, y = a.get(field), b.get(field)
            if x == y or field == "level" and LEVELS.get(y, 2) < LEVELS.get(x, 2):
                continue
            if field in ("events", "calls", "choices") and isinstance(x, list) and isinstance(y, list):
                broken += [f"{key}: {field} lost {v}" for v in x if v not in y]
                added += [f"added: {key}: {field} {v}" for v in y if v not in x]
            elif field != "required" and not (field == "default" and x is None and a.get("required")) or field == "required" and y:
                broken.append(f"{key}: {field} changed from {json.dumps(x)} to {json.dumps(y)}")
    return broken, added


def at(root, ref):
    """The surface of the commit `ref`: its surface.json, or else collected from its files."""
    tree = Tree(root, ref)
    text = tree.read(FILE)
    return json.loads(text) if text else collect(tree)


def _fail(message):
    ci.error(message, title="public surface")
    return 1


def against(root, ref, new):
    if os.path.isfile(ref):
        with open(ref, encoding="utf-8") as f:
            old = json.load(f)
        folder = os.path.join(root, "changelog.d")
        added_files = [f"changelog.d/{n}" for n in os.listdir(folder)] if os.path.isdir(folder) else []
    else:
        base = git(root, "merge-base", ref, "HEAD").strip()
        tree = Tree(root, base)
        if FILE not in tree.paths:
            print(f"note: the base has no {FILE}, so there is nothing to compare with")
            return 0
        old = json.loads(tree.read(FILE))
        added_files = git(root, "diff", "--name-only", "--diff-filter=A", base, "--", "changelog.d").split()
    broken, added = compare(old, new)
    for line in broken:
        print(f"broken: {line}")
    for line in added:
        print(line)
    tree = Tree(root)
    says_so = any(breaking_lines(tree.read(p) or "") for p in added_files if not p.endswith("README.md"))
    if broken and not says_so:
        for line in broken:
            _fail(f"{line}. Keep it as it was, or add a changelog fragment changelog.d/<issue>-<topic>.md whose "
                  "bullet starts with **Breaking** and says what a project has to change.")
        return 1
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    how = p.add_mutually_exclusive_group()
    how.add_argument("--write", action="store_true")
    how.add_argument("--against", metavar="REF_OR_FILE")
    p.add_argument("--root", default=".")
    a = p.parse_args(argv)
    try:
        new = collect(Tree(a.root))
        path = os.path.join(a.root, FILE)
        if a.write:
            with open(path, "w", encoding="utf-8") as f:
                f.write(render(new))
            print(f"wrote {FILE}: {len(new)} entries")
            return 0
        code = against(a.root, a.against, new) if a.against else 0
        with open(path, encoding="utf-8") as f:
            current = f.read()
        if current != render(new):
            broken, added = compare(json.loads(current), new)
            for line in broken + added:
                print(line)
            return _fail(f"{FILE} is out of date; run python3 scripts/public_surface.py --write and commit it")
    except (OSError, ValueError, SyntaxError) as e:   # a workflow that cannot be read is a ValueError
        return _fail(str(e))
    if not code:
        print(f"ok: public surface, {len(new)} entries")
    return code


if __name__ == "__main__":
    sys.exit(main())
