"""Move a project from Botværk 0.14.0 to 1.0 (docs/migrate.md): `python3 -m botvaerk_migrate [root] --to <release commit>`.

The names and the steps are data in renames.json; this file applies them line by line (no YAML or JSON rewrite). A dry
run prints a diff; `--write` changes the files. It reads and writes only files under the project root, follows no symlink
and never calls the network. Standard library only. Exit 0 = nothing to do or written, 1 = changes pending, 2 = error."""
import argparse
import difflib
import json
import os
import re
import subprocess
import sys

from botvaerk_checks.lib import protected

TABLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "renames.json")
READ = re.compile(r"\.(md|py|sh|ya?ml|json)$|(^|/)CODEOWNERS$")
HISTORY = re.compile(r"(^|/)(CHANGELOG\.md$|changelog\.d/|docs/adr/|node_modules/)")
WORKFLOW = re.compile(r"^\.github/workflows/[^/]+\.ya?ml$")
CONFIGS = (".botvaerk/config.json", ".botvaerk/labels.json")
SIMPLE_KEYS = re.compile(r"\b(required_checks|target_branches|merge_methods|post_merge_workflow|accept_dispatch_runs):")


class MigrateError(Exception):
    pass


def load_table():
    with open(TABLE, encoding="utf-8") as f:
        return json.load(f)


def _word(old):
    """`old` where no letter, digit, `_` or `-` continues it."""
    head = r"(?<![\w-])" if old[0].isalnum() else ""
    return re.compile(head + re.escape(old) + (r"(?![\w-])" if old[-1].isalnum() else ""))


def _rules(table, scope):
    """[(pattern, new)] for one kind of file: "workflows", "config" or "docs"."""
    return [(_word(old), new) for old, new, scopes in table["migration"]["replace"] if scope in scopes.split()]


def _sub(line, rules):
    for pattern, new in rules:
        line = pattern.sub(lambda _: new, line)
    return line


def _git(root, *args):
    """The output of a local git command, or None where there is no git repository."""
    try:
        r = subprocess.run(["git", "-C", root, "-c", "core.fsmonitor=false", *args], capture_output=True, text=True,
                           env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"})
    except OSError:
        return None
    return r.stdout if r.returncode == 0 else None


def _files(root, use_git):
    listed = _git(root, "ls-files", "-z", "-co", "--exclude-standard") if use_git else None
    if listed is not None:
        return sorted(set(filter(None, listed.split("\0"))))
    out = []
    for top, dirs, names in os.walk(root):  # never follows a linked folder
        dirs[:] = [d for d in dirs if d not in (".git", "node_modules") and not os.path.exists(os.path.join(top, d, ".git"))]
        links = [d for d in dirs if os.path.islink(os.path.join(top, d))]
        out += [os.path.relpath(os.path.join(top, n), root).replace(os.sep, "/") for n in names + links]
    return sorted(out)


def read_project(root, use_git=True):
    """({path: text}, [(path, why it is left alone)]). `root` is a real path."""
    texts, left = {}, []
    vendored = os.path.isdir(os.path.join(root, "toolkit", "botvaerk_checks"))
    for rel in _files(root, use_git):
        full = os.path.join(root, rel)
        real = os.path.realpath(full)
        if real != full:  # a symlink, or a file reached through one
            if not real.startswith(root + os.sep):
                left.append((rel, "a link that leads out of the project; it is not followed"))
            continue
        if not READ.search(rel) or HISTORY.search(rel) or vendored and rel.startswith("toolkit/") or not os.path.isfile(full):
            continue
        try:
            with open(full, encoding="utf-8", newline="") as f:
                texts[rel] = f.read()
        except UnicodeDecodeError:
            left.append((rel, "not UTF-8 text, so it was not read"))
    return texts, left


def _indent(line):
    return len(line) - len(line.lstrip(" "))


def _blank(line):
    return not line.strip() or line.lstrip().startswith("#")


def _jobs(lines):
    """[(start, end)] of every job of a workflow written in block style."""
    at = next((i for i, x in enumerate(lines) if re.match(r"jobs:\s*(#.*)?$", x)), None)
    if at is None:
        return []
    starts, child, end = [], None, len(lines)
    for i in range(at + 1, len(lines)):
        if _blank(lines[i]):
            continue
        child = _indent(lines[i]) if child is None else child
        if _indent(lines[i]) == 0:
            end = i
            break
        if _indent(lines[i]) == child:
            starts.append(i)
    return list(zip(starts, starts[1:] + [end]))


def _mapping(lines, i):
    """The line numbers of the step (or block) mapping that holds the key on line `i`."""
    depth = _indent(lines[i].replace("- ", "  ", 1))
    out = [i]
    for step in (-1, 1):
        j = i + step
        while 0 <= j < len(lines) and (_blank(lines[j]) or _indent(lines[j]) >= depth):
            out.append(j)
            j += step
        if step < 0 and j >= 0 and lines[j].lstrip().startswith("- "):
            out.append(j)  # the step's first key, on the line of its dash
    return out


def pin_workflow(lines, repo, to, version):
    """Moves the pins of this repository in one workflow to `to`. Returns (lines, [line numbers of simple merge bot jobs])."""
    lines, simple, skip = list(lines), [], set()
    uses = re.compile(r"""^(\s*(?:-\s+)?uses:\s*["']?""" + re.escape(repo) + r"""/[^@"'\s]+@)([^"'\s#$]+)(.*)$""", re.I | re.S)
    ref = re.compile(r"""^(\s*(?:-\s+)?ref:\s*["']?)([^"'\s#$]+)(.*)$""", re.S)
    toolkit_ref = re.compile(r"""(\btoolkit_ref:[ \t]*["']?)([^"'\s#,}$]+)""")
    for start, end in _jobs(lines):
        body = "".join(x for x in lines[start:end] if not _blank(x))
        if re.search(re.escape(repo) + r"/\S*reusable-merge-bot\.yml@", body) and SIMPLE_KEYS.search(body) and "action:" not in body:
            simple.append(next(i for i in range(start, end) if "reusable-merge-bot.yml@" in lines[i]) + 1)
            skip.update(range(start, end))
        elif to and any(uses.match(x) for x in lines[start:end]):
            for i in range(start, end):
                if not _blank(lines[i]):
                    lines[i] = toolkit_ref.sub(lambda m: m[1] + to, lines[i])
    if not to:
        return lines, simple
    for i, line in enumerate(lines):
        if i in skip or _blank(line):
            continue
        m = uses.match(line)
        if m:
            tail = m[3]
            if version and "#" in tail:
                tail = re.sub(r"\bv?\d+\.\d+\.\d+\b", "v" + version.lstrip("v"), tail)
            lines[i] = m[1] + to + tail
        elif re.search(r"""\brepository:\s*["']?""" + re.escape(repo) + r"""["']?\s*(#.*)?$""", line.rstrip(), re.I):
            for j in _mapping(lines, i):
                lines[j] = ref.sub(lambda m: m[1] + to + m[3], lines[j])
    return lines, simple


def edit_config(text, table, to, has_simple):
    """config.json and labels.json as text: exact `uses:` values move to `to`, names are renamed."""
    if to:
        keep = "(?![^\"@]*reusable-merge-bot)" if has_simple else ""
        text = re.sub(r'("' + re.escape(table["migration"]["repo"]) + "/" + keep + r'[^"@]+@)[0-9a-fA-F]{40}(")',
                      lambda m: m[1] + to + m[2], text)
    text = re.sub(r'("file":\s*"[^"]*reusable-next-bot\.yml",\s*"jobs":\s*\[[^\]]*?)"next"', r'\1"merge"', text)
    rules = _rules(table, "config")
    # a label that is listed under both names stays: the old one is still on open pull requests
    rules = [(p, new) for p, new in rules if not re.search(r'"name":\s*"' + re.escape(new) + '"', text)]
    return "".join(_sub(x, rules) for x in text.splitlines(True))


def edit_doc(lines, rules):
    """Old names inside inline code spans only; fenced blocks are left and reported."""
    out, fenced, left = [], False, []
    for number, line in enumerate(lines, 1):
        if re.match(r"\s*(```|~~~)", line):
            fenced = not fenced
        elif fenced:
            if _sub(line, rules) != line:
                left.append(number)
        else:
            line = re.sub(r"(`+)(.+?)\1", lambda m: m[1] + _sub(m[2], rules) + m[1], line)
        out.append(line)
    return out, left


def _item(what, why, where="outside the files"):
    return {"what": what, "why": why, "where": where}


def plan(root, to=None, version=None, use_git=True):
    """(changes {path: (old text, new text)}, by hand [items]). Without `to` only names are judged, not pins."""
    table = load_table()
    mig = table["migration"]
    root = os.path.realpath(root)
    texts, left = read_project(root, use_git)
    changes, hand, simple = {}, [_item("check this file yourself", why, rel) for rel, why in left], []
    for rel, text in texts.items():  # workflows first: config.json needs to know about the simple merge bot
        if WORKFLOW.match(rel):
            lines, found = pin_workflow(text.splitlines(True), mig["repo"], to, version)
            simple += [f"{rel}:{n}" for n in found]
            changes[rel] = "".join(_sub(x, _rules(table, "workflows")) for x in lines)
    for rel, text in texts.items():
        if rel in CONFIGS:
            changes[rel] = edit_config(text, table, to, bool(simple))
        elif rel.endswith(".md"):
            lines, fenced = edit_doc(text.splitlines(True), _rules(table, "docs"))
            changes[rel] = "".join(lines)
            hand += [_item("rename the old name in this code block", "only inline code spans are changed", f"{rel}:{n}") for n in fenced]
    changes = {rel: (texts[rel], new) for rel, new in changes.items() if new != texts[rel]}
    hand += [_item(mig["simple"]["what"], mig["simple"]["why"], where) for where in simple]
    config = texts.get(CONFIGS[0], "")
    try:
        protected.from_config_text(config or None)
    except ValueError as e:
        hand.append(_item("fix protected_paths (no `null`, entries from the repository root)", str(e), CONFIGS[0]))
    for d in mig["by_hand"]:
        for rel, text in texts.items():
            new = changes.get(rel, (None, text))[1]
            if not re.search(d["files"], rel) or not re.search(d.get("if", ""), new) \
                    or "unless" in d and re.search(d["unless"], new) or "unless_config" in d and d["unless_config"] in config:
                continue
            m = re.search(d["pattern"], new)
            if m:
                hand.append(_item(d["what"], d["why"], f"{rel}:{new.count(chr(10), 0, m.start()) + 1}"))
    if to and changes:  # once, by the run that moves the project
        joined = "\n".join(texts.values())
        hand += [_item(a["what"], a["why"]) for a in mig["after"] if re.search(a.get("if", ""), joined)]
    return changes, hand


def diff(changes):
    out = []
    for rel, (old, new) in sorted(changes.items()):
        for line in difflib.unified_diff(old.splitlines(True), new.splitlines(True), "a/" + rel, "b/" + rel):
            out.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
    return "".join(out)


def write(root, changes):
    for rel, (_, new) in sorted(changes.items()):
        full = os.path.join(root, rel)
        if os.path.realpath(full) != full:
            raise MigrateError(f"{rel} became a link; not written")
        with open(full, "w", encoding="utf-8", newline="") as f:
            f.write(new)


def main(argv=None):
    p = argparse.ArgumentParser(prog="botvaerk_migrate", description="Move a project from Botværk 0.14.0 to 1.0.",
                                epilog="Exit codes: 0 nothing to do or written, 1 changes pending (dry run), 2 error.")
    p.add_argument("root", nargs="?", default=".", help="project root (default: .)")
    p.add_argument("--to", required=True, help="the release commit to pin, 40 hex")
    p.add_argument("--version", help="release number, written in the comment behind a pin")
    p.add_argument("--write", action="store_true", help="change the files (default: dry run, prints a diff)")
    p.add_argument("--force", action="store_true", help="write although the git tree has uncommitted changes")
    try:
        a = p.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    try:
        if not re.fullmatch(r"[0-9a-f]{40}", a.to):
            raise MigrateError("--to must be a full commit sha (40 hex, lower case)")
        if not os.path.isdir(a.root):
            raise MigrateError(f"{a.root} is not a folder")
        root = os.path.realpath(a.root)
        if a.write and not a.force and _git(root, "status", "--porcelain"):
            raise MigrateError("the git tree has uncommitted changes; commit or stash them, or pass --force")
        changes, hand = plan(root, a.to, a.version)
        if changes and not a.write:
            print(diff(changes), end="")
        if a.write:
            write(root, changes)
    except (MigrateError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if not changes:
        print("Nothing to do in the files.")
    else:
        print(f"{'Changed' if a.write else 'Would change'} {len(changes)} file(s)." + ("" if a.write else " Run again with --write."))
    if hand:
        print("\nLeft for you to do by hand:")
        for item in hand:
            print(f"- {item['what']}\n  where: {item['where']}\n  why: {item['why']}")
    return 1 if changes and not a.write else 0


if __name__ == "__main__":
    sys.exit(main())
