"""Move a project from Botværk 0.14.0 to 1.0 (docs/migrate.md): `python3 -m botvaerk_migrate [root] --to <release commit>`.

The names and the steps are data in renames.json; this file changes values in place (no YAML or JSON rewrite). A dry
run prints a diff; `--write` changes the files. It reads and writes only files under the project root, follows no symlink
and never calls the network. Standard library only. Exit 0 = nothing to do or written, 1 = changes pending, 2 = error."""
import argparse
import difflib
import json
import os
import re
import subprocess
import sys

from botvaerk_checks.checks import build_pipefail as pipefail
from botvaerk_checks.lib import protected, replace_files, rules, yaml_spans
from botvaerk_checks.lib.yaml_spans import Scalar, child, word

TABLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "renames.json")
READ = re.compile(r"\.(md|py|sh|ya?ml|json)$|(^|/)(CODEOWNERS|Makefile)$")
HISTORY = re.compile(r"(^|/)(CHANGELOG\.md$|changelog\.d/|docs/adr/|node_modules/)")
WORKFLOW = re.compile(r"^\.github/workflows/[^/]+\.ya?ml$")
ACTION = re.compile(r"^\.github/actions/.+/action\.ya?ml$")
CONFIGS = (".botvaerk/config.json", ".botvaerk/labels.json")
SIMPLE_KEYS = re.compile("required_checks|target_branches|merge_methods|post_merge_workflow|accept_dispatch_runs")


class MigrateError(Exception):
    pass


def load_table():
    with open(TABLE, encoding="utf-8") as f:
        return json.load(f)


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


def _line(text, offset):
    return text.count("\n", 0, offset) + 1


class _File:
    """One workflow, action or config file: the edits it gets, by place in the text."""

    def __init__(self, rel, text, mig, to, version):
        self.rel, self.text, self.mig, self.to, self.version = rel, text, mig, to, version
        self.edits, self.unmoved, self.old, self.simple = {}, [], [], []
        self.blocked = set()  # (workflow, ref) of calls that stay as they are

    def set(self, scalar, new, start=None, end=None):
        if scalar.value != new:
            self.edits[(scalar.start if start is None else start, scalar.end if end is None else end)] = new

    def sub(self, scalar, pattern, new):
        """Replaces inside one value, keeping the rest of its text."""
        for m in re.finditer(pattern, scalar.value):
            self.edits[(scalar.start + m.start(), scalar.start + m.end())] = new

    def result(self):
        out = self.text
        for (start, end), new in sorted(self.edits.items(), reverse=True):
            out = out[:start] + new + out[end:]
        return out

    def leave(self, scalar, why):
        start = scalar.start + len(scalar.value) - len(scalar.value.lstrip())  # a folded value starts on a later line
        self.unmoved.append((why, f"{self.rel}:{_line(self.text, start)}"))

    def ref(self, scalar, ref):
        if ref in self.mig["old_refs"]:
            self.old.append(f"{self.rel}:{_line(self.text, scalar.start)}")

    def ours(self, uses):
        """(path, ref) of a `uses:` value of this repository, else None."""
        m = re.fullmatch(re.escape(self.mig["repo"]) + r"(/[^@\s]+)?@(\S+)", word(uses), re.I)
        return (m[1] or "", m[2]) if m else None

    def pin(self, uses, ref):
        """Moves one `uses:` to the release, its workflow name with it."""
        start = uses.start + uses.value.index("@") + 1
        self.ref(uses, ref)
        if self.to:
            self.set(uses, self.to, start, uses.start + len(uses.value))
            comment = re.compile(r"""["']?[,}\]]*[ \t]*#[^\n]*""").match(self.text, uses.end)
            if self.version and comment:
                m = re.search(r"\bv?\d+\.\d+\.\d+\b", comment[0])  # the first: what follows is history
                if m:
                    self.edits[(uses.end + m.start(), uses.end + m.end())] = "v" + self.version.lstrip("v")
        for old, new in self.mig["workflows"].items():
            if "/" + old + "@" in uses.value:
                self.sub(uses, re.escape(old), new)

    def steps(self, steps):
        """Steps of one job or action. Returns True when a toolkit checkout moves to the release."""
        moved = False
        for step in steps if isinstance(steps, list) else ():
            uses = child(step, "uses")
            if self.ours(uses):
                self.pin(uses, self.ours(uses)[1])
            elif self.mig["repo"] + "/" in word(uses):
                self.leave(uses, "this uses: value cannot be read")
            with_ = child(step, "with")
            repository = word(child(with_, "repository")).lower()
            if repository != self.mig["repo"]:
                if self.mig["repo"] in word(with_) or repository.strip() == self.mig["repo"]:
                    self.leave(with_, "this checkout cannot be read")
                continue
            ref = child(with_, "ref")
            if ref is None:
                continue
            if not re.fullmatch(r"[\w./-]+", word(ref)):
                self.leave(with_["repository"][0], "the ref of this toolkit checkout is not a plain value")
                continue
            self.ref(ref, ref.value)
            if self.to:
                self.set(ref, self.to)
                moved = True
        return moved

    def call(self, job, uses, path, ref):
        """A job that calls a reusable workflow of this repository: everything moves together, or nothing does."""
        name = path.rsplit("/", 1)[-1]
        with_ = child(job, "with")
        inputs = with_ if isinstance(with_, dict) else {}
        toolkit_ref = child(with_, "toolkit_ref")
        why = None
        if name == "merge-bot.yml":  # before 0.14.0 this was the simple merge bot, which is gone
            self.simple.append(f"{self.rel}:{_line(self.text, uses.start)}")
            self.blocked.add((name, ref))
            return False
        if name == "reusable-merge-bot.yml" and ref != self.to:
            simple = [k for k in inputs if SIMPLE_KEYS.fullmatch(k)]
            if simple and "action" not in inputs:
                self.simple.append(f"{self.rel}:{_line(self.text, uses.start)}")
                self.blocked.add((name, ref))
                return False
            if simple or "action" not in inputs:
                why = "it is not clear which of the two merge bots this calls"
        if with_ is not None and not isinstance(with_, dict):
            why = "the inputs of this call cannot be read"
        elif toolkit_ref is not None and not re.fullmatch(r"[\w./-]+", word(toolkit_ref)):
            why = "toolkit_ref is not a plain value, and it must equal the pin"
        if why:
            self.leave(uses, why)
            self.blocked.add((name, ref))
            self.ref(uses, ref)
            return False
        self.pin(uses, ref)
        if toolkit_ref is not None and self.to:
            self.set(toolkit_ref, self.to)
        for key, (_, value) in inputs.items():
            if key in ("unblock_label", "revert_label") and word(value) in self.mig["labels"]:
                self.set(value, self.mig["labels"][value.value])
            elif key in ("pr_checks", "tested_checks", "protected_required_checks") and isinstance(value, Scalar):
                self.sub(value, r"(?<=/ )next bot(?![\w -])", "merge bot")
        label = child(job, "name")
        if word(label) == "next bot":
            self.set(label, "merge bot")
        return True

    def workflow(self, doc):
        jobs = child(doc, "jobs")
        renamed = {}
        for job_id, (key, job) in jobs.items() if isinstance(jobs, dict) else ():
            uses = child(job, "uses")
            found = self.ours(uses)
            if found:
                rule = self.mig["jobs"].get(job_id)
                name = found[0].rsplit("/", 1)[-1]
                name = self.mig["workflows"].get(name, name)  # the job rule names the workflow as it is called now
                if self.call(job, uses, *found) and rule and name == rule["calls"] and rule["new"] not in jobs:
                    self.set(key, rule["new"])
                    renamed[job_id] = rule["new"]
            elif self.mig["repo"] + "/" in word(uses):
                self.leave(uses, "this uses: value cannot be read")
            elif isinstance(job, Scalar) and self.mig["repo"] in job.value:
                self.leave(job, "this job cannot be read")
            self.modules(job, self.steps(child(job, "steps")))
        for job_id, (_, job) in jobs.items() if renamed else ():
            needs = child(job, "needs")
            for need in needs if isinstance(needs, list) else [needs]:
                if word(need) in renamed:
                    self.set(need, renamed[need.value])
        for old, new in renamed.items():
            for m in re.finditer(r"\bneeds\." + re.escape(old) + r"(?![\w-])", self.text):
                self.edits[(m.start() + 6, m.end())] = new
        return renamed

    def modules(self, job, moved):
        """A moved package is renamed only in a job whose checkout moves with it."""
        steps = child(job, "steps")
        for step in steps if moved and isinstance(steps, list) else ():
            run = child(step, "run")
            for old, new in self.mig["modules"].items():
                if isinstance(run, Scalar):
                    self.sub(run, r"(?<=-m )" + re.escape(old) + r"(?![\w.])", new)

    def config(self, doc, blocked, jobs_renamed):
        if self.rel.endswith("labels.json"):
            names = [word(child(x, "name")) for x in doc] if isinstance(doc, list) else []
            for entry in doc if isinstance(doc, list) else ():
                name, reader = child(entry, "name"), child(entry, "reader")
                new = self.mig["labels"].get(word(name))
                if new and new not in names and word(reader).startswith("toolkit/"):
                    self.set(name, new)
                if word(reader) in self.mig["readers"] and (not new or new not in names):
                    self.set(reader, self.mig["readers"][reader.value])
            return
        params = child(doc, "params", "build.merge-bot-env-only")
        allowed = child(params, "allowed_reusables")
        for value in allowed if isinstance(allowed, list) else ():
            path, _, ref = word(value).partition("@")
            if not path.lower().startswith(self.mig["repo"] + "/"):
                continue
            name = path.rsplit("/", 1)[-1]
            if any(n == name and (not ref or r == ref) for n, r in blocked):
                self.leave(value, "a call with this value stays as it is")
            elif ref:
                self.pin(value, ref)
            else:
                for old, new in self.mig["workflows"].items():
                    self.sub(value, "(?<=/)" + re.escape(old) + "$", new)
        files = child(params, "allowed_files")
        for entry in files if isinstance(files, list) else ():
            listed = child(entry, "jobs")
            for job in listed if isinstance(listed, list) else ():
                new = jobs_renamed.get((word(child(entry, "file")), word(job)))
                if new:
                    self.set(job, new)


def edit_files(texts, mig, to, version):
    """Runs every workflow, action and config file through `_File`. Returns ({path: _File}, [(path, why not read)])."""
    files, unread, jobs_renamed, blocked = {}, [], {}, set()
    for rel in sorted(texts, key=lambda r: (r in CONFIGS, r)):  # workflows first: config.json depends on them
        if not (WORKFLOW.match(rel) or ACTION.match(rel) or rel in CONFIGS):
            continue
        f = _File(rel, texts[rel], mig, to, version)
        try:
            doc = yaml_spans.load(texts[rel])
        except yaml_spans.Unreadable as e:
            if re.search("botvaerk|next", texts[rel], re.I):
                unread.append((rel, f"it cannot be read safely ({e}); nothing in it was changed"))
            continue
        files[rel] = f
        if rel in CONFIGS:
            f.config(doc, blocked, jobs_renamed)
            continue
        if ACTION.match(rel):
            f.modules(doc["runs"][1] if isinstance(doc, dict) and "runs" in doc else None,
                      f.steps(child(doc, "runs", "steps")))
        else:
            jobs_renamed.update({(rel, old): new for old, new in f.workflow(doc).items()})
        blocked |= f.blocked
    return files, unread


def edit_doc(text, mig, own):
    """A code span that is exactly an old name; fenced blocks and other spans are left and reported.
    `own`: file names of the project, so a span that means its own file stays."""
    spans = {old: new for old, new in mig["spans"].items() if old.rsplit("/", 1)[-1] not in own}
    out, fenced, left = [], False, []
    for number, line in enumerate(text.splitlines(True), 1):
        if re.match(r"\s*(```|~~~)", line):
            fenced = not fenced
        else:
            if not fenced:
                line = re.sub(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)", lambda m: m[1] + spans.get(m[2], m[2]) + m[1], line)
            code = line if fenced else " ".join(re.findall(r"`+([^`]+)`+", line))
            if re.search(mig["old_name"], code):
                left.append(number)
        out.append(line)
    return "".join(out), left


def _item(what, why, where="outside the files"):
    return {"what": what, "why": why, "where": where}


def _once(hand):
    """One item for each file and line."""
    out, at = [], {}
    for item in hand:
        seen = at.get(item["where"]) if re.search(r":\d+$", item["where"]) else None
        if seen is None:
            at[item["where"]] = item = dict(item)
            out.append(item)
        elif item["what"] not in seen["what"]:
            seen["what"] += "; " + item["what"]
            seen["why"] += "; " + item["why"]
    return out


def _old_call(text, mig):
    """True when `text` names this repository with an old name or a 0.14.0 pin."""
    text = re.sub(r"(?m)(^|\s)#.*", "", text)  # a comment may say where a pin came from
    return mig["repo"] in text.lower() and (bool(re.search(mig["old_name"], text)) or any(r in text for r in mig["old_refs"]))


def plan(root, to=None, version=None, use_git=True):
    """(changes {path: (old text, new text)}, by hand [items], places with an old name or a 0.14.0 pin, read or not).
    Without `to` no pin is moved; the changes then only say where old names are."""
    table = load_table()
    mig = table["migration"]
    root = os.path.realpath(root)
    texts, left = read_project(root, use_git)
    hand = [_item("check this file yourself", why, rel) for rel, why in left]
    files, unread = edit_files(texts, mig, to, version)
    hand += [_item("check this file yourself", why, rel) for rel, why in unread]
    changes = {rel: f.result() for rel, f in files.items()}
    own = {rel.rsplit("/", 1)[-1] for rel in texts}
    for rel, text in texts.items():
        if rel.endswith(".md"):
            changes[rel], lines = edit_doc(text, mig, own)
            hand += [_item("an old name is in this code; change it if it means Botværk's", "only a code span that is exactly the name is changed", f"{rel}:{n}") for n in lines]
    changes = {rel: (texts[rel], new) for rel, new in changes.items() if new != texts[rel]}
    simple, old = [], [rel for rel, _ in unread if _old_call(texts[rel], mig)]
    for rel, f in files.items():
        simple += f.simple
        old += f.old
        hand += [_item("move this pin yourself, and its names and toolkit_ref with it", why, where) for why, where in f.unmoved]
    hand += [_item(mig["simple"]["what"], mig["simple"]["why"], where) for where in simple]
    for rel, text in texts.items():
        if rel.startswith(".github/"):
            try:
                found = pipefail.problems(rel, changes.get(rel, (None, text))[1]) if WORKFLOW.match(rel) or ACTION.match(rel) else []
            except (rules.WorkflowError, RecursionError):
                found = []
            hand += [_item("add `set -o pipefail` or `shell: bash` to the step", problem, rel) for problem in found]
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
                hand.append(_item(d["what"], d["why"], f"{rel}:{_line(new, m.start())}"))
    for rel, text in texts.items():
        if WORKFLOW.match(rel) or ACTION.match(rel) or rel in CONFIGS:
            new = changes.get(rel, (None, text))[1]
            for number, line in enumerate(new.splitlines(), 1):
                if line.lstrip().startswith("#"):
                    continue
                if _old_call(line, mig):
                    old.append(f"{rel}:{number}")
                if any(i["where"] == f"{rel}:{number}" for i in hand):
                    continue
                labelled = rel.endswith("labels.json") and any(f'"{x}"' in new for x in mig["labels"].values())
                if re.search(mig["old_name"], line) and not labelled:
                    hand.append(_item("an old name is left here; change it if it means Botværk's", "the command changes only what it is sure of", f"{rel}:{number}"))
                elif any(ref in line for ref in mig["old_refs"]) and f"{rel}:{number}" not in simple and rel not in CONFIGS and "toolkit_ref" not in line:
                    hand.append(_item("a 0.14.0 commit or tag is left here; move it if it pins Botværk", "the command did not move it", f"{rel}:{number}"))
    if to and changes:  # once, by the run that moves the project
        joined = "\n".join(texts.values())
        hand += [_item(a["what"], a["why"]) for a in mig["after"] if re.search(a.get("if", ""), joined)]
    return changes, _once(hand), sorted(set(old + simple))


def diff(changes):
    out = []
    for rel, (old, new) in sorted(changes.items()):
        for line in difflib.unified_diff(old.splitlines(True), new.splitlines(True), "a/" + rel, "b/" + rel):
            out.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
    return "".join(out)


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
        changes, hand, _ = plan(root, a.to, a.version)
        if changes and not a.write:
            print(diff(changes), end="")
        if a.write:
            replace_files.write(root, changes)
    except (MigrateError, replace_files.WriteError, OSError) as e:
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
