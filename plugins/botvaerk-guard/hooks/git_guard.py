"""Claude Code PreToolUse hook: enforce the branch strategy (see the `branching` skill) on git/gh commands.

Blocks (exit 2, reason on stderr, which Claude sees):
  - committing or merging while on a protected branch (default main, release; entries may be globs such
    as batch/* or rc/*, matched with fnmatch)
  - pushing to a protected branch (any form: `origin main`, `<url> HEAD:batch/x`, `HEAD:refs/heads/batch/x`,
    `+src:batch/x`, `--delete`, or a bare `git push` while a protected branch is checked out), and plain
    --force (use --force-with-lease on your own branch). Pushing your own claude/* branch stays allowed.
  - creating a branch not named <prefix><type>-<issue>-<topic> or <prefix><type>-<topic> (lowercase, digits, -);
    types in require_issue_types (default feat, fix) must name the issue number
  - merging a pull request in the forms the hook can see: `gh pr merge` (also `gh pr -R o/r merge`),
    `gh api .../pulls/N/merge` (any method, also repositories/<id>/...), `gh api .../merges` (POST), a GraphQL
    mergePullRequest / enablePullRequestAutoMerge, and `curl`/`wget` against .../pulls/N/merge or .../merges
    (any method, globbed URLs, GraphQL data), also inside `bash -c`, `eval`, `timeout`, `xargs`. A command
    built at run time (variables, encoded strings, scripts) is invisible to it: the platform's branch
    protection and the merge bot are the real guard. Only the owner or the bot merges, never the agent
  - more push bypasses: `heads/x` / `refs/heads/x` / `@` destinations, glob refspecs (a `*` in the
    destination), `--all`, `--mirror`, `-c remote.<n>.push=<protected>`, combined short flags such as `-uf`
  - a `git push` or `gh pr create` that is otherwise allowed, when the toolkit's local checks FAIL: it runs
    `python3 -m botvaerk_checks run --event local --format md --context local --base origin/main` (PYTHONPATH =
    the toolkit dir, cwd = where the command runs), once per push / PR creation in the command line (also
    behind `git --no-pager`, `command git`, `bash -c '...'`, `gh -R o/r pr create`, `gh api -X POST .../pulls`).
    Blocks on exit 1 (findings) and on exit 2 with `error:` on stderr (broken repo config/checks). Tooling
    problems fail open with one warning line: no toolkit, python missing, 60 s timeout, a traceback, other exits.
  - Write / Edit of a file that another CODEOWNERS area owns, in a worktree with a claimed area (see area_guard.py)
  - in a repo with `.botvaerk/root-files.json`: commands that could switch off the git pre-push hook, any push while
    that hook is not installed, and, opt-in, blanket staging (see root_guard.py). What a push may send is judged by
    the hook itself (prepush.py), not here
The branch is read from the working tree each git command actually runs in: its own -C path, or the
directory an earlier `cd`/`pushd` in the same command line moved to (so a worktree on a claude/ branch
can commit while the main checkout sits on main). If that directory can't be worked out, it falls back
to the session's directory.
Optional config: $CLAUDE_PROJECT_DIR/.botvaerk/config.json with protected_branches, branch_prefix,
allowed_types, require_issue_types, toolkit_path (toolkit dir, relative to CLAUDE_PROJECT_DIR; env
BOTVAERK_TOOLKIT is the fallback; neither set = no pre-push checks and no area claim check). Everything else passes. This hook does not affect the owner's own terminal (the git pre-push hook of a repo with the root list does); GitHub branch
protection covers that.
"""

import fnmatch
import json
import os
import re
import shlex
import subprocess
import sys

import area_guard
import root_guard

DEFAULTS = {
    "protected_branches": ["main", "release"],
    "branch_prefix": "claude/",
    "allowed_types": ["feat", "fix", "chore", "docs", "eval", "sec"],
    "require_issue_types": ["feat", "fix"],
}


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    path = os.path.join(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd(), ".botvaerk", "config.json")
    try:
        with open(path, encoding="utf-8") as f:
            user = json.load(f)
        for key in DEFAULTS:
            value = user.get(key)
            if isinstance(value, type(DEFAULTS[key])) and (value or key == "require_issue_types"):
                cfg[key] = value  # an empty require_issue_types list is allowed: no type needs an issue
    except Exception:
        pass
    return cfg


def toolkit_dir() -> str | None:
    """Existing toolkit dir from config `toolkit_path` (relative to the project dir) or env BOTVAERK_TOOLKIT."""
    project = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    cand = None
    try:
        with open(os.path.join(project, ".botvaerk", "config.json"), encoding="utf-8") as f:
            value = json.load(f).get("toolkit_path")
        if isinstance(value, str) and value:
            cand = os.path.normpath(os.path.join(project, os.path.expanduser(value)))
    except Exception:
        pass
    if not cand and os.environ.get("BOTVAERK_TOOLKIT"):
        cand = os.path.abspath(os.path.expanduser(os.environ["BOTVAERK_TOOLKIT"]))
    return cand if cand and os.path.isdir(cand) else None


def run_toolkit(where: str | None, extra: list | None = None) -> None:
    """Run the toolkit's local checks before a push / PR in `where`.

    Blocks on a real FAIL (exit 1) and on an engine-reported error (exit 2 with stderr starting `error:`: a
    broken .botvaerk config or project check, which the agent itself can edit). Fails open, with one warning
    line, only when the tooling is absent or broken on its own: no toolkit dir, cannot start (python
    missing), timeout, a Python traceback, or any other exit code (argparse usage error, crash)."""
    tk = toolkit_dir()
    if not tk:
        print("botvaerk-guard: warning: no toolkit found (toolkit_path / BOTVAERK_TOOLKIT); pre-push checks skipped.",
              file=sys.stderr)
        return
    env = dict(os.environ)
    env["PYTHONPATH"] = tk + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    cmd = [sys.executable, "-m", "botvaerk_checks", "run", "--event", "local", "--format", "md",
           "--context", "local", "--base", "origin/main"] + list(extra or [])
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60, cwd=where or None, env=env)
    except Exception as e:  # timeout, cannot start
        print(f"botvaerk-guard: warning: toolkit checks did not run ({type(e).__name__}); allowing.", file=sys.stderr)
        return
    crashed = "Traceback (most recent call last)" in r.stderr
    if not crashed and r.returncode == 1:
        print("Blocked by the toolkit's local checks (fix the findings, then push again):\n"
              + (r.stdout or "") + (r.stderr or ""), file=sys.stderr)
        sys.exit(2)
    if not crashed and r.returncode == 2 and r.stderr.lstrip().startswith("error:"):
        print("Blocked: the toolkit's checks could not run because of an error in the repo's own config or checks "
              "(fix it, then push again):\n" + r.stderr, file=sys.stderr)
        sys.exit(2)
    if r.returncode != 0:
        print(f"botvaerk-guard: warning: toolkit checks exited {r.returncode} (tooling problem, not a FAIL); allowing.",
              file=sys.stderr)


CFG = load_config()
PROTECTED = list(CFG["protected_branches"])
PREFIX = CFG["branch_prefix"]
TYPES = CFG["allowed_types"]
ISSUE_TYPES = CFG["require_issue_types"]
TOPIC = r"[a-z0-9]+(-[a-z0-9]+)*"
NAME = re.compile("^" + re.escape(PREFIX) + "(" + "|".join(re.escape(t) for t in TYPES) + r")-(?:([0-9]+)-)?(" + TOPIC + ")$")


def is_protected(branch: str) -> bool:
    """True when `branch` equals or matches (fnmatch glob) a protected_branches entry."""
    return bool(branch) and any(fnmatch.fnmatchcase(branch, p) for p in PROTECTED)


def name_problem(name: str) -> str | None:
    """None when the branch name follows the policy, else a reason (same rule as the CI check)."""
    m = NAME.match(name)
    if not m:
        return (f"should be {PREFIX}<type>-<issue>-<topic> or {PREFIX}<type>-<topic>, e.g. "
                f"{PREFIX}{TYPES[0]}-12-netcheck (types: {', '.join(TYPES)}; lowercase letters, digits, single dashes).")
    if m.group(1) in ISSUE_TYPES and not m.group(2):
        return f"type '{m.group(1)}' needs the issue number: {PREFIX}{m.group(1)}-<issue>-<topic>."
    return None


def check_pushed_name(dst: str, current: str) -> None:
    """Block pushing a branch under PREFIX whose name breaks the policy (it was never checked at creation)."""
    why = name_problem(dst) if dst.startswith(PREFIX) else None
    if why:
        block(f"branch name '{dst}' {why} Rename it before the first push: "
              f"git branch -m {current} {PREFIX}<type>-<issue>-<topic>")


def block(why: str) -> None:
    print(f"Blocked by the branch strategy (branching skill): {why}", file=sys.stderr)
    sys.exit(2)


def current_branch(where: str | None = None) -> str:
    """Branch checked out in the working tree at `where` (None = the hook's own directory)."""
    args = ["git"] + (["-C", where] if where else []) + ["branch", "--show-current"]
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        return ""


def resolve(base: str | None, path: str) -> str | None:
    """Join `path` onto `base`; None when it can't be known (variables, missing dir)."""
    if "$" in path or "`" in path or base is None:
        return None
    path = os.path.expanduser(path)
    full = os.path.normpath(os.path.join(base, path))
    return full if os.path.isdir(full) else None


def session_dirs(cwd: str | None) -> list:
    return [cwd or os.getcwd(), os.environ.get("CLAUDE_PROJECT_DIR")]


def check(cmd: str, cwd: str | None = None) -> None:
    """Apply the branch rules; then, for every push / PR creation that passed them, run the toolkit checks."""
    runs: list = []  # (working dir, extra toolkit args), one per push / PR creation
    guard = root_guard.Guard(cwd or os.getcwd())
    try:
        _check(cmd, cwd, runs, guard)
        dirs = root_guard.install.repos(session_dirs(cwd)) + guard.dirs + [where for where, _ in runs]
        try:
            root_guard.hook_check(cmd, dirs)
        except root_guard.Refuse as e:
            refuse_root(e)
        seen = set()
        for where, extra in runs:
            key = (where, tuple(extra))
            if key not in seen:
                seen.add(key)
                run_toolkit(where, extra)
    finally:
        for p in _body_tmp:
            try:
                os.unlink(p)
            except OSError:
                pass


SEP_CHARS = ";&|\n()"
SHELLS = ("bash", "sh", "zsh", "dash", "ksh")
WRAPPERS = ("command", "env", "sudo", "exec", "nohup", "time", "nice", "builtin")


def segments(cmd: str) -> list[list[str]]:
    """Split a command line into simple commands (word lists), keeping quoted strings whole."""
    try:
        lex = shlex.shlex(cmd, posix=True, punctuation_chars=SEP_CHARS + "<>")
        lex.whitespace_split = True
        lex.whitespace = " \t\r"
        lex.commenters = ""
        tokens = list(lex)
    except ValueError:
        return [cmd.split()]
    segs: list[list[str]] = [[]]
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if set(t) <= set(SEP_CHARS) or (set(t) <= set("&|") and t):
            segs.append([])
        elif set(t) <= set("<>&") and ("<" in t or ">" in t):  # redirection: drop it, its target and a fd number
            if segs[-1] and segs[-1][-1].isdigit():
                segs[-1].pop()
            i += 1
        else:
            segs[-1].append(t)
        i += 1
    return [s for s in segs if s]


def strip_prefix(words: list[str]) -> list[str]:
    """Drop leading shell keywords, VAR=x assignments and wrappers like `command`, `env`, `sudo`."""
    while words:
        w = words[0]
        if w in ("then", "do", "else", "elif", "if", "while", "until", "{", "!"):
            words = words[1:]
        elif "=" in w and not w.startswith("-") and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w):
            words = words[1:]
        elif os.path.basename(w) == "timeout":
            words = words[1:]
            while words and words[0].startswith("-"):
                words = words[2:] if words[0] in ("-s", "-k", "--signal", "--kill-after") else words[1:]
            words = words[1:]  # the duration
        elif os.path.basename(w) == "xargs":
            words = words[1:]
            while words and words[0].startswith("-"):
                words = words[2:] if words[0] in ("-I", "-n", "-P", "-L", "-d", "-E", "-s", "-a") else words[1:]
        elif os.path.basename(w) in WRAPPERS:
            words = words[1:]
            while words and (words[0].startswith("-") or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0])):
                words = words[1:]
        else:
            break
    return words


def gh_args(words: list[str]) -> list[str]:
    """gh arguments after its global -R/--repo flag (so `gh -R o/r pr create` becomes `pr create`)."""
    args = words[1:]
    while args and (args[0] in ("-R", "--repo") or args[0].startswith(("--repo=", "-R"))) and args[0].startswith("-"):
        args = args[2:] if args[0] in ("-R", "--repo") else args[1:]
    if args[:1] == ["pr"]:  # `gh pr -R o/r merge`: drop the flag wherever it sits
        rest, i = [], 1
        while i < len(args):
            if args[i] in ("-R", "--repo"):
                i += 1
            elif not (args[i].startswith("--repo=") or (args[i].startswith("-R") and len(args[i]) > 2)):
                rest.append(args[i])
            i += 1
        args = ["pr"] + rest
    return args


def api_post_pulls(args: list[str]) -> str | None:
    """For `gh api ...`: 'create' if it POSTs to repos/o/r/pulls; 'merge' for any call to pulls/N/merge, a POST to
    repos/o/r/merges or a GraphQL mergePullRequest; else None."""
    if not args or args[0] != "api":
        return None
    rest = args[1:]
    if any("mergePullRequest" in w or "enablePullRequestAutoMerge" in w for w in rest):
        return "merge"
    method = None
    has_fields = False
    endpoint = None
    i = 0
    while i < len(rest):
        w = rest[i]
        if w in ("-X", "--method") and i + 1 < len(rest):
            method = rest[i + 1].upper()
            i += 1
        elif w.startswith("--method="):
            method = w.split("=", 1)[1].upper()
        elif w.startswith("-X") and len(w) > 2:
            method = w[2:].upper()
        elif w in ("-f", "-F", "--field", "--raw-field", "--input"):
            has_fields = True
            i += 1
        elif w.startswith("-"):
            if w in ("-H", "--header", "-q", "--jq", "-t", "--template", "--hostname", "--cache", "-p", "--preview"):
                i += 1
        elif endpoint is None:
            endpoint = w
        i += 1
    if not endpoint:
        return None
    endpoint = endpoint.split("?")[0].strip("/")
    if re.search(r"(^|/)(repos/[^/]+/[^/]+|repositories/[0-9]+)/pulls/[0-9]+/merge$", endpoint):
        return "merge"
    if re.search(r"(^|/)(repos/[^/]+/[^/]+|repositories/[0-9]+)/merges$", endpoint) and (method == "POST" or (method is None and has_fields)):
        return "merge"
    if re.search(r"(^|/)repos/[^/]+/[^/]+/pulls$", endpoint) and (method == "POST" or (method is None and has_fields)):
        return "create"
    return None


def pr_body_args(words: list[str], where: str | None) -> list[str]:
    """Toolkit args that hand `gh pr create`'s body to the local context."""
    for i, w in enumerate(words):
        val = words[i + 1] if i + 1 < len(words) else None
        if w in ("--body-file", "-F") and val and val != "-":
            path = os.path.join(where, os.path.expanduser(val)) if where else None
            return ["--body-file", path] if path and os.path.isfile(path) else []
        if w in ("--body", "-b") and val is not None:
            import tempfile
            fd, path = tempfile.mkstemp(prefix="botvaerk-body-", suffix=".md")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(val)
            _body_tmp.append(path)
            return ["--body-file", path]
    return []


_body_tmp: list = []


MERGE_URL = re.compile(r"/(repos/[^/\s]+/[^/\s]+|repositories/[0-9]+)/(pulls/[0-9]+/merge|merges)(?:[/?#'\"]|$)")
GLOB_MERGE_URL = re.compile(r"/pulls.*merge|merges")  # only used on words that contain { } [ ]


def merge_word(w: str) -> bool:
    """A curl/wget argument that targets a merge endpoint (also globbed) or sends a GraphQL merge mutation."""
    if MERGE_URL.search(w) or "mergePullRequest" in w or "enablePullRequestAutoMerge" in w:
        return True
    return bool(re.search(r"[{}\[\]]", w) and GLOB_MERGE_URL.search(w))


def _push_refs(rest: list[str]) -> list[str]:
    """Refspecs of a `git push` (words after the remote, which may be a name or a URL)."""
    pos: list[str] = []
    i = 0
    while i < len(rest):
        w = rest[i]
        if w in ("--repo", "-o", "--push-option", "--receive-pack", "--exec"):
            i += 1
        elif not w.startswith("-") or w == "--":
            pos.append(w)
        i += 1
    return pos[1:]


def branch_of(dst: str, where: str | None) -> str:
    return current_branch(where) if dst in ("HEAD", "@") else dst


def _check(cmd: str, cwd: str | None, runs: list, root: "root_guard.Guard") -> None:
    here = cwd or os.getcwd()  # where the next simple command runs; None = unknown
    for words in segments(cmd):
        # GIT_DIR=... / GIT_WORK_TREE=... change which repo the command acts on
        opts = [w.replace("GIT_DIR=", "--git-dir=", 1).replace("GIT_WORK_TREE=", "--work-tree=", 1)
                for w in words if w.startswith(("GIT_DIR=", "GIT_WORK_TREE="))]
        words = strip_prefix(words)
        if not words:
            continue
        prog = os.path.basename(words[0])
        if prog in ("cd", "pushd"):
            target = next((w for w in words[1:] if not w.startswith("-")), "~")
            here = resolve(here, target)
            root.dirs += [here] if here else []
            continue
        if prog in SHELLS:  # bash -c '...' / sh -lc "...": check the inner command line too
            for i, w in enumerate(words[1:], 1):
                if re.match(r"^-[A-Za-z]*c[A-Za-z]*$", w) and i + 1 < len(words):
                    _check(words[i + 1], here, runs, root)
                    break
            continue
        if prog == "eval":
            _check(" ".join(words[1:]), here, runs, root)
            continue
        if prog in ("curl", "wget"):
            if any(merge_word(w) for w in words[1:]):
                block("agents never merge pull requests; the owner or the project's merge bot merges.")
            continue
        if prog == "gh":
            args = gh_args(words)
            kind = None
            if args[:2] == ["pr", "merge"]:
                kind = "merge"
            elif args[:2] == ["pr", "create"]:
                kind = "create"
            else:
                kind = api_post_pulls(args)
            if kind == "merge":
                block("agents never merge pull requests; the owner or the project's merge bot merges.")
            if kind == "create":
                runs.append((here, pr_body_args(args, here) if args[:2] == ["pr", "create"] else []))
            continue
        if prog != "git":
            continue
        args = words[1:]
        where = here
        while args and args[0].startswith("-"):
            if args[0] == "-C" and len(args) > 1:
                where = resolve(where, args[1])
                args = args[2:]
            elif args[0] == "-c" and len(args) > 1:
                m = re.match(r"^remote\.[^=]*\.push=(.*)$", args[1], re.I)
                if m:
                    d = m.group(1).split(":")[-1].removeprefix("+").removeprefix("refs/heads/").removeprefix("heads/")
                    if "*" in d or is_protected(branch_of(d, where)):
                        block(f"remote push config pointing at '{d}' would push to a protected branch.")
                opts += args[:2]
                args = args[2:]
            elif args[0] in ("--git-dir", "--work-tree", "--namespace", "--exec-path") and len(args) > 1:
                if args[0] in ("--git-dir", "--work-tree"):
                    opts += args[:2]
                args = args[2:]
            else:  # --no-pager, -P, -p, --bare, --git-dir=..., ...
                if args[0].startswith(("--git-dir=", "--work-tree=")):
                    opts.append(args[0])
                args = args[1:]
        if not args:
            continue
        sub, rest = args[0], args[1:]
        # unknown directory: fall back to the session's directory (the stricter behaviour)
        branch = current_branch(where) if where else current_branch()
        if sub in ("commit", "merge", "cherry-pick", "revert", "am") and is_protected(branch):
            block(f"you're on '{branch}'. Start a branch from a fresh main: "
                  f"git fetch origin main && git switch -c {PREFIX}<type>-<topic> origin/main")
        if sub == "push":
            if "--force" in rest or any(re.match(r"^-[A-Za-z]*f[A-Za-z]*$", w) for w in rest):
                block("plain --force can overwrite others' work; use --force-with-lease on your own branch.")
            if "--all" in rest or "--mirror" in rest or "--branches" in rest:
                block("`git push --all` / `--mirror` would update protected branches; push your own branch by name.")
            refs = _push_refs(rest)
            for r in refs:
                dst = r.split(":")[-1].removeprefix("+")
                if "*" in dst or "*" in r:
                    block("glob refspecs can reach protected branches; push your own branch by name.")
                dst = dst.removeprefix("refs/heads/").removeprefix("heads/")
                if dst in ("HEAD", "@"):
                    dst = branch
                if is_protected(dst):
                    block(f"never push to '{dst}'. Push your {PREFIX}... branch and open a PR.")
                if r.split(":")[0] and "--delete" not in rest and "-d" not in rest:
                    check_pushed_name(dst, branch)
            if not refs and is_protected(branch):
                block(f"you're on '{branch}'; pushing it is not allowed.")
            if not refs:
                check_pushed_name(branch, branch)
            runs.append((where, []))
        new = None
        if sub in ("checkout", "switch"):
            for flag in ("-b", "-B", "-c", "-C", "--create", "--force-create"):
                if flag in rest and rest.index(flag) + 1 < len(rest):
                    new = rest[rest.index(flag) + 1]
        elif sub == "branch" and rest and not rest[0].startswith("-"):
            new = rest[0]
        elif sub == "worktree" and "-b" in rest and rest.index("-b") + 1 < len(rest):
            new = rest[rest.index("-b") + 1]
        if new:
            why = name_problem(new.strip("'\""))
            if why:
                block(f"branch name '{new}' {why}")
        try:
            root.command(where, opts, sub, rest)
        except root_guard.Refuse as e:
            refuse_root(e)


def refuse_root(why) -> None:
    print(f"Blocked by the repo root guard: {why}", file=sys.stderr)
    sys.exit(2)


def main() -> int:
    try:
        data = json.load(sys.stdin)
    except Exception:
        return 0
    tool_input = data.get("tool_input") or {}
    target = tool_input.get("file_path") or tool_input.get("notebook_path")
    if target:  # Write / Edit: keep hands off the hooks of a configured repo
        inside = re.search(r"^(.*?)[/\\]\.git[/\\](hooks[/\\]|config$)", str(target))
        if inside and root_guard.install.configured(inside.group(1)):
            refuse_root(f"{target} belongs to git's hooks or config, which the pre-push guard relies on.")
        why = area_guard.refusal(os.path.join(data.get("cwd") or os.getcwd(), str(target)), toolkit_dir())
        if why:
            print(f"Blocked by the area claim: {why}", file=sys.stderr)
            return 2
        return 0
    cmd = tool_input.get("command") or ""
    if re.search(r"git|\bgh\b|curl|wget", cmd):
        check(cmd, data.get("cwd"))
    elif cmd:  # e.g. a script that pushes
        root_guard.install.sweep(session_dirs(data.get("cwd")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
