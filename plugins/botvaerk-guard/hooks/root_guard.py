"""The part of the repo root guard that runs in the PreToolUse hook (git_guard.py). Pushes are NOT judged here: the git
pre-push hook (prepush.py, installed by install.py) sees the real refs and commits.

Active only in a repo that has `.botvaerk/root-files.json`:
  - a command that could switch the git hook off is refused, and so is any push while the hook is not installed
  - with `block_blanket_staging`, `git add -A` / `git add .` / `git commit -a` and the like are refused
"""
import os
import re
import shlex

import install
from prepush import PATH, Refuse, Repo

DISABLES = re.compile(r"--no-v(?!erbose)[a-z]*|hookspath|\.git/hooks|hooks/pre-push|--git-path[ =]hooks|send-pack|http-push|"
                      r"BOTVAERK_PRIVATE_SOURCES=",
                      re.I)
PUSHES = re.compile(r"\bpush\b")
BUILTINS = {"add", "stage", "commit", "status", "log", "diff", "show", "push", "fetch", "pull", "checkout", "switch",
            "branch", "merge", "rebase", "reset", "remote", "config", "rm", "mv", "restore", "tag", "worktree", "stash"}


def hook_check(cmd, dirs):
    """Plain text match on the command (no shell parsing), for every configured repo among `dirs`."""
    text = re.sub(r"""['"\\]""", "", cmd.replace("\\\n", ""))
    for where in dict.fromkeys(dirs):
        if not install.configured(where):
            continue
        found = DISABLES.search(text)
        if found:
            raise Refuse(f"'{found.group(0)}' could bypass or switch off the git pre-push hook, which this repo relies "
                         "on. Leave hooks alone; if this is only text in a message, put it in a file.")
        why = install.ensure(where)
        if why and PUSHES.search(text):
            raise Refuse(f"the git pre-push hook is not installed in {where} ({why}), so no push is allowed.")


def broad(pathspec, repo):
    """True when `git add <pathspec>` can pick up files at the root that nobody named."""
    if pathspec.startswith(":") or "$" in pathspec or "`" in pathspec:
        return True
    if any(c in pathspec.removeprefix("./").split("/")[0] for c in "*?["):
        return True
    code, top = repo.git("rev-parse", "--show-toplevel")
    base = repo.where or os.getcwd()
    full = os.path.realpath(os.path.join(base, os.path.expanduser(pathspec)))
    return code != 0 or (os.path.realpath(top.strip()) + os.sep).startswith(full.rstrip(os.sep) + os.sep)


def blanket(repo, sub, rest):
    if sub in ("add", "stage"):
        flags, specs = [], []
        for i, w in enumerate(rest):
            if w == "--":
                specs += rest[i + 1:]
                break
            (flags if w.startswith("-") else specs).append(w)
        short = "".join(f[1:] for f in flags if not f.startswith("--"))
        if "n" in short or "--dry-run" in flags:
            return False
        everything = "A" in short or any(len(f) > 3 and ("--all".startswith(f) or "--no-ignore-removal".startswith(f))
                                         for f in flags)
        return (everything and not specs) or any(broad(s, repo) for s in specs)
    if sub == "commit":
        i = 0
        while i < len(rest) and rest[i] != "--":
            w = rest[i]
            if w in ("--message", "--file", "--reuse-message", "--reedit-message", "--template", "--author", "--date"):
                i += 1
            elif w in ("--al", "--all"):
                return True
            elif w.startswith("-") and not w.startswith("--"):
                for k, ch in enumerate(w[1:], 1):
                    if ch == "a":
                        return True
                    if ch in "mFCct":  # takes a value: the rest of the word, or the next one
                        i += 1 if k == len(w) - 1 else 0
                        break
                    if ch in "Su":  # optional attached value
                        break
            i += 1
    return False


class Guard:
    def __init__(self, session_dir):
        self.session_dir = session_dir
        self.dirs = []  # where the command line cds to or runs git, when that is known

    def command(self, where, opts, sub, rest, depth=0):
        """Judge `git <opts> <sub> <rest>` run in `where` (None = unknown). Raises Refuse."""
        repo = Repo(where or self.session_dir, opts)
        self.dirs += [where] if where else []
        if sub not in BUILTINS and depth < 5:
            alias = repo.git("config", "--get", f"alias.{sub}")[1].strip()
            if alias and repo.settings():
                if alias.startswith("!"):
                    if any(w in alias for w in ("add", "commit")):
                        raise Refuse(f"'git {sub}' is a shell alias the guard cannot inspect; run the git command itself.")
                else:
                    words = shlex.split(alias) + rest
                    if words:
                        return self.command(where, opts, words[0], words[1:], depth + 1)
        elif sub in ("add", "stage", "commit"):
            try:
                found = repo.settings()
            except Refuse:
                found = None  # a broken list must not stop the commit that repairs it; pushing stays refused
            if found and found[1] and blanket(repo, sub, rest):
                raise Refuse(f"blanket staging (`git {sub}` of everything) is off in this repo ({PATH}); "
                             "name the files: git add <path> ...")
