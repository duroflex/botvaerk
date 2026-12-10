"""Claude Code PreToolUse hook: enforce the branch strategy (see the `branching` skill) on git/gh commands.

Blocks (exit 2, reason on stderr, which Claude sees):
  - committing or merging while on a protected branch (default main, release)
  - pushing to a protected branch, and plain --force (use --force-with-lease on your own branch)
  - creating a branch not named <prefix><type>-<issue>-<topic> or <prefix><type>-<topic> (lowercase, digits, -);
    types in require_issue_types (default feat, fix) must name the issue number
  - merging a pull request (only the owner merges)
  - a `git push` or `gh pr create` that is otherwise allowed, when the toolkit's local checks FAIL: it runs
    `python3 -m botvaerk_checks run --event local --format md` (PYTHONPATH = the toolkit dir, cwd = where the
    command runs) and blocks on exit 1 with the findings on stderr. Tooling errors fail open: no toolkit
    configured or found, any other exit code (not implemented, crash) or the 60 s timeout print one warning
    line on stderr and allow.
The branch is read from the working tree each git command actually runs in: its own -C path, or the
directory an earlier `cd`/`pushd` in the same command line moved to (so a worktree on a claude/ branch
can commit while the main checkout sits on main). If that directory can't be worked out, it falls back
to the session's directory.
Optional config: $CLAUDE_PROJECT_DIR/.botvaerk/config.json with protected_branches, branch_prefix,
allowed_types, require_issue_types, toolkit_path (toolkit dir, relative to CLAUDE_PROJECT_DIR; env
BOTVAERK_TOOLKIT is the fallback; neither set = no pre-push checks). Everything else passes. The owner's own terminal is not affected; GitHub branch
protection covers that.
"""

import json
import os
import re
import shlex
import subprocess
import sys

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


def run_toolkit(where: str | None) -> None:
    """Run the toolkit's local checks before a push / PR. Blocks only on a real FAIL (exit 1)."""
    tk = toolkit_dir()
    if not tk:
        print("botvaerk-guard: warning: no toolkit found (toolkit_path / BOTVAERK_TOOLKIT); pre-push checks skipped.",
              file=sys.stderr)
        return
    env = dict(os.environ)
    env["PYTHONPATH"] = tk + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    try:
        r = subprocess.run([sys.executable, "-m", "botvaerk_checks", "run", "--event", "local", "--format", "md"],
                           capture_output=True, text=True, timeout=60, cwd=where or None, env=env)
    except Exception as e:  # timeout, cannot start
        print(f"botvaerk-guard: warning: toolkit checks did not run ({type(e).__name__}); allowing.", file=sys.stderr)
        return
    # an uncaught Python exception also exits 1; that is a crash, not a check FAIL
    if r.returncode == 1 and "Traceback (most recent call last)" not in r.stderr:
        print("Blocked by the toolkit's local checks (fix the findings, then push again):\n"
              + (r.stdout or "") + (r.stderr or ""), file=sys.stderr)
        sys.exit(2)
    if r.returncode != 0:
        print(f"botvaerk-guard: warning: toolkit checks exited {r.returncode} (crash or not a FAIL); allowing.", file=sys.stderr)


CFG = load_config()
PROTECTED = set(CFG["protected_branches"])
PREFIX = CFG["branch_prefix"]
TYPES = CFG["allowed_types"]
ISSUE_TYPES = CFG["require_issue_types"]
TOPIC = r"[a-z0-9]+(-[a-z0-9]+)*"
NAME = re.compile("^" + re.escape(PREFIX) + "(" + "|".join(re.escape(t) for t in TYPES) + r")-(?:([0-9]+)-)?(" + TOPIC + ")$")


def name_problem(name: str) -> str | None:
    """None when the branch name follows the policy, else a reason (same rule as the CI check)."""
    m = NAME.match(name)
    if not m:
        return (f"should be {PREFIX}<type>-<issue>-<topic> or {PREFIX}<type>-<topic>, e.g. "
                f"{PREFIX}{TYPES[0]}-12-netcheck (types: {', '.join(TYPES)}; lowercase letters, digits, single dashes).")
    if m.group(1) in ISSUE_TYPES and not m.group(2):
        return f"type '{m.group(1)}' needs the issue number: {PREFIX}{m.group(1)}-<issue>-<topic>."
    return None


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


def check(cmd: str, cwd: str | None = None) -> None:
    """Apply the branch rules; then, if a push / PR creation passed them, run the toolkit checks once."""
    tk_where: list = []
    _check(cmd, cwd, tk_where)
    if tk_where:
        run_toolkit(tk_where[0])


def _check(cmd: str, cwd: str | None, tk_where: list) -> None:
    here = cwd or os.getcwd()  # where the next simple command runs; None = unknown
    # look at each simple command separately: a && b ; c | d
    for part in re.split(r"&&|\|\||;|\||\n", cmd):
        try:
            words = shlex.split(part, posix=True)
        except ValueError:
            words = part.strip().split()
        if not words:
            continue
        if words[0] in ("cd", "pushd"):
            target = next((w for w in words[1:] if not w.startswith("-")), "~")
            here = resolve(here, target)
            continue
        # skip leading env assignments and "git -C dir" style options
        while words and "=" in words[0] and not words[0].startswith("-"):
            words = words[1:]
        if len(words) >= 3 and words[0] == "gh" and words[1] == "pr" and words[2] == "merge":
            block("agents never merge pull requests; the owner merges.")
        if len(words) >= 3 and words[0] == "gh" and words[1] == "pr" and words[2] == "create" and not tk_where:
            tk_where.append(here)
        if not words or words[0] != "git":
            continue
        args = words[1:]
        where = here
        while args and args[0] in ("-C", "-c"):
            if args[0] == "-C" and len(args) > 1:
                where = resolve(where, args[1])
            args = args[2:]
        if not args:
            continue
        sub, rest = args[0], args[1:]
        # unknown directory: fall back to the session's directory (the stricter behaviour)
        branch = current_branch(where) if where else current_branch()
        if sub in ("commit", "merge", "cherry-pick", "revert", "am") and branch in PROTECTED:
            block(f"you're on '{branch}'. Start a branch from a fresh main: "
                  f"git fetch origin main && git switch -c {PREFIX}<type>-<topic> origin/main")
        if sub == "push":
            if "--force" in rest or "-f" in rest:
                block("plain --force can overwrite others' work; use --force-with-lease on your own branch.")
            for r in rest:
                target = r.split(":")[-1].removeprefix("refs/heads/").lstrip("+")
                if target == "HEAD":
                    target = branch
                if target in PROTECTED:
                    block(f"never push to '{target}'. Push your {PREFIX}... branch and open a PR.")
            if not [r for r in rest if not r.startswith("-")][1:] and branch in PROTECTED:
                block(f"you're on '{branch}'; pushing it is not allowed.")
            if not tk_where:
                tk_where.append(where)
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


def main() -> int:
    try:
        data = json.load(sys.stdin)
    except Exception:
        return 0
    cmd = (data.get("tool_input") or {}).get("command") or ""
    if "git" in cmd or "gh " in cmd:
        check(cmd, data.get("cwd"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
