"""Keep unexpected files off the repo root before anything leaves the machine. Used by git_guard.py.

Active only in a repo that has `.botvaerk/root-files.json` (read from the remote default branch when it is there, else
from the working tree): `{"allow": [<root name>, ...], "block_blanket_staging": false}`.
  - `git push` is refused when any commit it would send adds a root file or directory that is not in `allow`.
  - With `block_blanket_staging`, `git add -A` / `git add .` / `git commit -a` and the like are refused.
Once active it fails closed: a push the hook cannot inspect is refused. It sees only the command line, so it also
refuses a push that follows a command which can create commits or move refs in the same line.
"""
import json
import os
import shlex
import subprocess
import time

PATH = ".botvaerk/root-files.json"
BUDGET = 40  # seconds; a hook that is killed does not block, so give up (and refuse) before that
# git subcommands that cannot add commits or move what a later push in the same line sends
HARMLESS = {"status", "log", "diff", "show", "rev-parse", "rev-list", "ls-files", "ls-remote", "ls-tree", "describe",
            "cat-file", "merge-base", "grep", "blame", "version", "help", "add", "stage", "rm", "mv", "restore", "push"}
# never looked up as aliases (git ignores an alias with a builtin's name)
BUILTINS = HARMLESS | {"remote", "commit", "merge", "cherry-pick", "revert", "am", "rebase", "pull", "reset", "checkout", "switch",
                       "branch", "tag", "fetch", "config", "worktree", "stash", "init", "clone", "clean", "update-ref",
                       "commit-tree", "fast-import", "filter-branch", "symbolic-ref", "send-pack", "subtree",
                       "update-index", "notes", "bisect", "apply", "gc", "submodule", "sparse-checkout"}


class Refuse(Exception):
    pass


class Repo:
    """Git queries for one simple command: its directory and its global options."""

    def __init__(self, where, opts):
        self.where, self.opts = where, list(opts)

    def git(self, *args):
        env = dict(os.environ, GIT_NO_REPLACE_OBJECTS="1")
        try:
            r = subprocess.run(["git", *self.opts, *args], cwd=self.where, env=env, capture_output=True, text=True,
                               errors="surrogateescape", timeout=BUDGET)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise Refuse(f"git did not run ({type(e).__name__}), so the root allowlist cannot be checked.")
        return r.returncode, r.stdout

    def config(self, key):
        return self.git("config", "--get", key)[1].strip()

    def settings(self, remote=None):
        """(allowed names, block_blanket_staging) or None when this repo has not opted in."""
        refs = [f"refs/remotes/{remote}/HEAD"] if remote else []
        refs += ["refs/remotes/origin/HEAD", "refs/remotes/origin/main", "refs/remotes/origin/master"]
        for ref in refs:
            code, text = self.git("show", f"{ref}:{PATH}")
            if code == 0:
                return parse(text)
        code, top = self.git("rev-parse", "--show-toplevel")
        path = os.path.join(top.strip(), PATH) if code == 0 and top.strip() else None
        if not path or not os.path.lexists(path):
            return None
        try:
            with open(path, encoding="utf-8") as f:
                return parse(f.read())
        except (OSError, UnicodeDecodeError) as e:
            raise Refuse(f"{PATH} cannot be read ({type(e).__name__}).")


def parse(text):
    try:
        data = json.loads(text)
        allow, block = data["allow"], data.get("block_blanket_staging", False)
        if (set(data) - {"allow", "block_blanket_staging"} or not isinstance(block, bool)
                or not isinstance(allow, list) or not all(isinstance(a, str) and a and "/" not in a for a in allow)):
            raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise Refuse(f'{PATH} is not valid; it must be {{"allow": ["<root name>", ...], "block_blanket_staging": bool}}.')
    return set(allow), block


def parse_push(rest):
    """(remote or None, refspecs, flags) of `git push`; flags holds "delete", "tags", "everything"."""
    pos, flags, repo_opt, i = [], set(), None, 0
    while i < len(rest):
        w = rest[i]
        if w == "--":
            pos += rest[i + 1:]
            break
        if w.startswith("--"):
            name, eq, value = w[2:].partition("=")
            full = lambda o: len(name) >= 2 and o.startswith(name)  # git accepts unique abbreviations
            if full("repo"):
                repo_opt = value if eq else (rest[i + 1] if i + 1 < len(rest) else None)
                i += 0 if eq else 1
            elif name in ("push-option", "receive-pack", "exec") and not eq:
                i += 1
            elif full("delete"):
                flags.add("delete")
            elif full("tags"):
                flags.add("tags")
            elif full("all") or full("mirror") or full("branches"):
                flags.add("everything")
        elif w.startswith("-") and len(w) > 1:
            for k, ch in enumerate(w[1:], 1):
                if ch == "o":
                    i += 1 if k == len(w) - 1 else 0
                    break
                if ch == "d":
                    flags.add("delete")
        else:
            pos.append(w)
        i += 1
    remote = pos[0] if pos else repo_opt
    refs, specs = [], iter(pos[1:])
    for r in specs:
        refs.append("refs/tags/" + next(specs, "") if r == "tag" else r)
    return remote, refs, flags


def default_remote(repo):
    branch = repo.git("branch", "--show-current")[1].strip()
    return (repo.config(f"branch.{branch}.pushRemote") or repo.config("remote.pushDefault")
            or repo.config(f"branch.{branch}.remote") or "origin")


def known_on(repo, remote):
    """rev-list arguments that leave out what the target already has; [] when that cannot be known."""
    if any(o.lower().startswith(("remote.", "url.")) and "url" in o.split("=")[0].lower() or
           o.lower().startswith("url.") for o in repo.opts):
        return []  # -c rewrites where the push goes
    names = repo.git("remote")[1].split()
    if remote not in names:  # a URL or a path: use the remote with the same URL, else leave nothing out
        remote = next((n for n in names if repo.config(f"remote.{n}.url") == remote), None)
    if not remote:
        return []
    push_url = repo.config(f"remote.{remote}.pushurl")
    if push_url and push_url != repo.config(f"remote.{remote}.url"):
        return []  # tracking refs describe the fetch URL, not where the push goes
    return ["--not", f"--remotes={remote}"]


def pushed_revs(repo, remote, refs, flags):
    """rev-list arguments naming what the push sends."""
    everything = ["--branches", "--tags"]
    if "everything" in flags or repo.config(f"remote.{remote}.mirror") == "true":
        return everything
    revs = ["--tags"] if "tags" in flags else []
    if not refs and "tags" not in flags:
        refs = repo.git("config", "--get-all", f"remote.{remote}.push")[1].split()
        if not refs:
            if repo.config("push.default") == "matching":
                return ["--branches"]
            refs = ["HEAD"]
    for r in refs:
        r = r.removeprefix("+")
        if r == ":":  # "matching": every branch that exists on both sides
            revs.append("--branches")
            continue
        src = r.split(":")[0]
        if not src:  # ":dst" deletes
            continue
        if "*" in src:
            return everything
        code, sha = repo.git("rev-parse", "--verify", "-q", "--end-of-options", src + "^{commit}")
        if code != 0:
            raise Refuse(f"cannot resolve '{src}' to a commit, so what it would push cannot be checked.")
        revs.append(sha.strip())
    return revs


def check_range(repo, allow, remote, revs):
    """Refuse when any commit in the range adds a root entry that none of its parents has and `allow` lacks."""
    start = time.monotonic()
    code, out = repo.git("rev-list", "--parents", *revs, *known_on(repo, remote), "--")
    if code != 0:
        raise Refuse("git rev-list failed, so the pushed commits cannot be checked.")
    cache = {}

    def root(sha):
        if sha not in cache:
            if time.monotonic() - start > BUDGET:
                raise Refuse("too many commits to check in time; push in smaller steps.")
            code, names = repo.git("ls-tree", "-z", "--name-only", "--full-tree", sha)
            if code != 0:
                raise Refuse(f"cannot read the tree of {sha[:12]}, so the pushed commits cannot be checked.")
            cache[sha] = set(filter(None, names.split("\0")))
        return cache[sha]

    for line in out.splitlines():
        sha, *parents = line.split()
        added = root(sha) - allow
        for p in parents:
            added -= root(p)
        if added:
            raise Refuse(f"commit {sha[:12]} adds {', '.join(repr(a) for a in sorted(added))} at the repo root, which "
                         f"is not on the allowlist in {PATH}. Rewrite the commit so it never contains it (a later "
                         "deletion still publishes it), or have the allowlist changed first.")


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


def harmless(sub, rest):
    if sub == "remote":
        return not rest or rest[0] in ("-v", "show", "get-url", "prune")
    if sub == "branch":
        return all(w in ("--show-current", "-v", "-vv", "-a", "-r", "--list") for w in rest)
    if sub == "fetch":
        return not any(":" in w and "://" not in w for w in rest)
    return sub in HARMLESS


class Guard:
    """State across the simple commands of one command line."""

    def __init__(self, session_dir):
        self.session_dir = session_dir
        self.earlier = None  # first command of the line that may have changed what a later push sends

    def command(self, where, opts, sub, rest, depth=0):
        """Judge `git <opts> <sub> <rest>` run in `where` (None = unknown). Raises Refuse."""
        repo = Repo(where or self.session_dir, opts)
        if sub not in BUILTINS and depth < 5:
            alias = repo.config(f"alias.{sub}")
            if alias and repo.settings():
                if alias.startswith("!"):
                    if any(w in alias for w in ("push", "add", "commit")):
                        raise Refuse(f"'git {sub}' is a shell alias the guard cannot inspect; run the git command itself.")
                else:
                    words = shlex.split(alias) + rest
                    if words:
                        return self.command(where, opts, words[0], words[1:], depth + 1)
        if sub in ("push", "send-pack") or (sub == "subtree" and "push" in rest):
            self.push(repo, where, sub, rest)
        elif sub in ("add", "stage", "commit"):
            try:
                found = repo.settings()
            except Refuse:
                found = None  # a broken list must not stop the commit that repairs it; pushing stays refused
            if found and found[1] and blanket(repo, sub, rest):
                raise Refuse(f"blanket staging (`git {sub}` of everything) is off in this repo ({PATH}); "
                             "name the files: git add <path> ...")
        if not harmless(sub, rest):
            self.earlier = self.earlier or f"git {sub}"

    def push(self, repo, where, sub, rest):
        remote, refs, flags = parse_push(rest)
        remote = remote or default_remote(repo)
        found = repo.settings(remote if "/" not in remote and ":" not in remote else None)
        if not found:
            return
        if sub != "push":
            raise Refuse(f"`git {sub}` cannot be inspected; use `git push`.")
        if where is None:
            raise Refuse("cannot tell which directory this push runs in; use git -C <literal path> push.")
        if self.earlier:
            raise Refuse(f"`{self.earlier}` in the same command line can change what is pushed; run the push on its own.")
        if any("$" in w or "`" in w for w in rest):
            raise Refuse("the push uses a variable or command substitution; write the remote and branch out.")
        if "delete" in flags:
            return
        check_range(repo, found[0], remote, pushed_revs(repo, remote, refs, flags))
