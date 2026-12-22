"""Which repos certainly have no `.botvaerk/root-files.json`, found with one git process for all of them.

Asking git repo by repo (prepush.Repo.settings) costs several processes each, on every command. Here the refs that
settings() reads are read from the files, and one `git cat-file` with every object store as an alternate says which of
them hold the list. Only a certain "no" is answered; anything listed, unusual or unreadable is left to settings().
Nothing is remembered between commands, so a repo that opts in is seen at the next one.
"""
import os
import re
import subprocess

from prepush import PATH

REFS = ["refs/remotes/origin/HEAD", "refs/remotes/origin/main", "refs/remotes/origin/master"]  # as Repo.read
# config that changes where the working tree, the refs or the objects are
UNUSUAL = re.compile(r"\[\s*include|(?:worktree|worktreeconfig|partialclone\w*|promisor|objectformat|refstorage)"
                     r"[ \t]*(?:=|\r?$)", re.I | re.M)


def text(path):
    """Contents of `path`; None when there is no such file."""
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except (FileNotFoundError, NotADirectoryError):
        return None


def look(where):
    """(git dir, object store, commit ids of REFS) of the repo at `where`, or None when settings() has to say."""
    try:
        if os.path.lexists(os.path.join(where, PATH)):
            return None
        gitdir = os.path.join(where, ".git")
        if os.path.isfile(gitdir):
            pointer = text(gitdir)
            if not pointer.startswith("gitdir: "):
                return None
            gitdir = os.path.join(where, pointer[8:].strip())
        if text(os.path.join(gitdir, "HEAD")) is None:
            return None
        common = os.path.join(gitdir, (text(os.path.join(gitdir, "commondir")) or ".").strip())
        common = os.path.realpath(common)
        objects, config = os.path.join(common, "objects"), text(os.path.join(common, "config"))
        if (config is None or UNUSUAL.search(config) or not os.path.isdir(objects) or os.pathsep in objects
                or os.path.exists(os.path.join(common, "reftable"))):
            return None
        packed = dict(reversed(line.split(" ", 1)) for line in (text(os.path.join(common, "packed-refs")) or "")
                      .splitlines() if line[:1] not in ("#", "^"))
        found = []
        for ref in REFS:
            for _ in range(5):
                value = (text(os.path.join(common, ref)) or packed.get(ref, "")).strip()
                if not value.startswith("ref: "):
                    break
                ref = value[5:]
            if value:
                if not re.fullmatch("[0-9a-f]{40}", value):
                    return None
                found.append(value)
        return common, objects, found
    except (OSError, ValueError):
        return None


def without_list(dirs):
    """The `dirs` that certainly have not opted in."""
    if any(v in os.environ for v in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY")):
        return set()
    seen = {d: look(d) for d in dict.fromkeys(filter(None, dirs))}
    seen = {d: s for d, s in seen.items() if s}
    ids = list(dict.fromkeys(sha for s in seen.values() for sha in s[2]))
    if not ids:
        return set(seen)
    env = dict(os.environ, GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1",
               GIT_ALTERNATE_OBJECT_DIRECTORIES=os.pathsep.join(dict.fromkeys(s[1] for s in seen.values())))
    asked = [q for sha in ids for q in (sha + "^{commit}", f"{sha}:{PATH}")]
    try:
        r = subprocess.run(["git", "--git-dir=" + next(s[0] for s in seen.values() if s[2]), "cat-file",
                            "--batch-check"], input="\n".join(asked) + "\n", env=env, capture_output=True, text=True,
                           errors="surrogateescape", timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return set()
    answers = r.stdout.splitlines()
    if r.returncode != 0 or len(answers) != len(asked):
        return set()
    unlisted = {sha for sha, commit, listed in zip(ids, answers[::2], answers[1::2])
                if not commit.endswith(" missing") and listed.endswith(" missing")}
    return {d for d, s in seen.items() if unlisted.issuperset(s[2])}
