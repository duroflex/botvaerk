"""git pre-push hook of botvaerk-guard. install.py copies it to <hooks dir>/pre-push.botvaerk.py; stdlib only.

git calls it with `<remote name or URL> <URL>` and one `<local ref> <local sha> <remote ref> <remote sha>` line per ref,
so it sees what is really sent, however the push was typed. In a repo with `.botvaerk/root-files.json` it refuses:
  - any sent commit that adds a root file or directory not in `allow` (also one a later commit deletes)
  - any update or deletion of a protected branch (.botvaerk/config.json `protected_branches`, default main, release)
  - a non-fast-forward update of anything but your own branches (`branch_prefix`, default claude/)
  - whatever content_guard.py finds in what would be published (secrets, private issue titles, files it cannot read), with its
    own rules and with gitleaks when that is installed
Then it runs `pre-push.local` (the hook that was there before), if any. In other repos it only does that last step.
"""
import fnmatch
import json
import os
import subprocess
import sys

PATH = ".botvaerk/root-files.json"
CONFIG = ".botvaerk/config.json"


class Refuse(Exception):
    pass


class Repo:
    def __init__(self, where=None, opts=()):
        self.where, self.opts = where, list(opts)

    def git(self, *args, stdin=None):
        env = dict(os.environ, GIT_NO_REPLACE_OBJECTS="1")
        try:
            r = subprocess.run(["git", *self.opts, *args], cwd=self.where, env=env, capture_output=True, text=True,
                               input=stdin, errors="surrogateescape", timeout=60)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise Refuse(f"git did not run ({type(e).__name__}), so the push rules cannot be checked.")
        return r.returncode, r.stdout

    def read_published(self, path, remote=None):
        """Text of `path` on the remote default branch, or None."""
        refs = [f"refs/remotes/{remote}/HEAD", f"refs/remotes/{remote}/main"] if remote else []
        refs += ["refs/remotes/origin/HEAD", "refs/remotes/origin/main", "refs/remotes/origin/master"]
        for ref in refs:
            code, text = self.git("show", f"{ref}:{path}")
            if code == 0:
                return text
        return None

    def read(self, path, remote=None):
        """Text of `path` from the remote default branch when it is there (an uncommitted or unmerged edit does not
        count), else from the working tree; None when it is in neither."""
        text = self.read_published(path, remote)
        if text is not None:
            return text
        code, top = self.git("rev-parse", "--show-toplevel")
        full = os.path.join(top.strip(), path) if code == 0 and top.strip() else None
        if not full or not os.path.lexists(full):
            return None
        try:
            with open(full, encoding="utf-8") as f:
                return f.read()
        except (OSError, UnicodeDecodeError) as e:
            raise Refuse(f"{path} cannot be read ({type(e).__name__}).")

    def settings(self, remote=None):
        """(allowed names, block_blanket_staging) or None when this repo has not opted in."""
        text = self.read(PATH, remote)
        return None if text is None else parse(text)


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


def branch_rules(repo, remote):
    protected, prefix = ["main", "release"], "claude/"
    try:
        data = json.loads(repo.read(CONFIG, remote) or "{}")
        value = data.get("protected_branches")
        if isinstance(value, list) and value and all(isinstance(v, str) for v in value):
            protected = value
        if isinstance(data.get("branch_prefix"), str) and data["branch_prefix"]:
            prefix = data["branch_prefix"]
    except (ValueError, AttributeError, RecursionError):
        pass  # a broken file keeps the defaults
    return protected, prefix


def zero(sha):
    return not sha.strip("0")


def check_ref(repo, rules, remote_ref, local_sha, remote_sha):
    protected, prefix = rules
    branch = remote_ref.removeprefix("refs/heads/") if remote_ref.startswith("refs/heads/") else None
    if branch and any(fnmatch.fnmatchcase(branch, p) for p in protected):
        raise Refuse(f"never push to '{branch}'. Push your {prefix}... branch and open a PR.")
    if zero(local_sha) or zero(remote_sha) or (branch and branch.startswith(prefix)):
        return
    if repo.git("merge-base", "--is-ancestor", remote_sha, local_sha)[0] != 0:
        raise Refuse(f"forced (non-fast-forward) update of '{remote_ref}'; only your own {prefix}... branches may be "
                     "rewritten.")


def on_target(repo, remote, url):
    """Remote-tracking refs that describe what `url` already has, as rev-list arguments ([] when unknown)."""
    if ".url=" in os.environ.get("GIT_CONFIG_PARAMETERS", "").lower().replace("'", "") or \
            "insteadof" in os.environ.get("GIT_CONFIG_PARAMETERS", "").lower():
        return []  # -c rewrites where the push goes
    for name in repo.git("remote")[1].split():
        if remote in (name, url) and repo.git("remote", "get-url", name)[1].strip() == url:
            return [f"--remotes={name}"]
    return []


def advertised(repo, url):
    """(object id, ref) pairs the push target itself lists, for when no remote-tracking refs describe it (a separate
    pushurl or pushInsteadOf, a bare URL). [] when it cannot be asked: then the whole history is judged."""
    # ls-remote applies insteadOf to its argument; it must ask the very address git is pushing to
    if repo.git("ls-remote", "--get-url", url)[1].strip() != url:
        return []
    try:
        code, out = repo.git("ls-remote", "--", url)
    except Refuse:
        return []
    return [tuple(line.split("\t", 1)) for line in out.splitlines()] if code == 0 else []


def behind(repo, listed):
    """True when the target's default branch, or a branch this clone tracks, is at a commit the clone lacks. What the
    target already has cannot be told apart from what is new then. Other refs do not count: a fetch may never bring
    them (PR refs, branches outside a narrow refspec), and every push would be refused."""
    remotes = repo.git("remote")[1].split()
    tracking = repo.git("for-each-ref", "--format=%(refname)", "refs/remotes")[1].split()
    known = {"HEAD"} | {"refs/heads/" + ref.removeprefix(f"refs/remotes/{name}/")
                        for name in remotes for ref in tracking if ref.startswith(f"refs/remotes/{name}/")}
    wanted = "".join(f"{sha}\n" for sha, ref in listed if ref in known)
    return bool(wanted) and any(line.endswith(" missing") for line in
                                repo.git("cat-file", "--batch-check", stdin=wanted)[1].splitlines())


def check_commits(repo, allow, tips, tracked, have):
    """Refuse when any commit reachable from `tips` but not from `tracked` (rev-list arguments) or `have` (ids) adds a root entry that none of its parents has
    and `allow` lacks. Returns those commits as [(sha, parents)] and, for the first that does, (sha, names) else
    None; the names may be private, so the content check has its say before they are printed."""
    if not tips:
        return [], None
    # on stdin, as a target can list more refs than a command line holds; ids we do not have are skipped
    code, out = repo.git("rev-list", "--parents", "--ignore-missing", "--stdin", *tips, "--not", *tracked, "--",
                         stdin="".join(f"^{h}\n" for h in have if not h.startswith("-")))
    if code != 0:
        raise Refuse("git rev-list failed, so the pushed commits cannot be checked.")
    cache, commits, stray = {}, [], None

    def root(sha):
        if sha not in cache:
            code, names = repo.git("ls-tree", "-z", "--name-only", "--full-tree", sha)
            if code != 0:
                raise Refuse(f"cannot read the tree of {sha[:12]}, so the pushed commits cannot be checked.")
            cache[sha] = set(filter(None, names.split("\0")))
        return cache[sha]

    for line in out.splitlines():
        sha, *parents = line.split()
        commits.append((sha, parents))
        added = root(sha) - allow
        for p in parents:
            added -= root(p)
        if added and not stray:
            stray = sha, sorted(added)
    return commits, stray


def check_content(repo, remote, url, new_refs, sent, commits):
    """Run content_guard.py; anything that keeps it from running refuses the push."""
    try:
        import content_guard
        top = repo.git("rev-parse", "--show-toplevel")[1].strip()
        allow = repo.read_published(content_guard.ALLOWFILE, remote)  # only what is merged, never the working tree
        config, ignore = (repo.read_published(p, remote) for p in (".gitleaks.toml", ".gitleaksignore"))
        found = content_guard.check(url, new_refs, sent, commits, top, allow, config, ignore)
    except Refuse:
        raise
    except Exception as e:  # the message of an unexpected error may quote what was read
        why = str(e) if type(e).__name__ == "Error" else type(e).__name__
        raise Refuse(f"the content check could not run: {why}. Nothing is sent until it can.")
    if found:
        raise Refuse("the content check found things that must not be published (the text itself is not shown):\n"
                     f"{found}\nRemove it from every commit (rewrite them; a later deletion still publishes it) or "
                     f"rename the ref. If the target already has the commit, run git fetch and push again. A false positive needs an entry in {content_guard.ALLOWFILE}, merged to the "
                     "default branch before this push (for a gitleaks:<rule> finding: a line "
                     "<full commit id>:<file>:<rule>:<line> in .gitleaksignore there); private titles cannot be allowed.")


def check(remote, url, lines):
    repo = Repo()
    name = remote if remote != url else None
    found = repo.settings(name)
    if not found:
        return
    rules = branch_rules(repo, name)
    tips, have, tracked = [], [], on_target(repo, remote, url)
    new_refs, sent = [], []
    for line in lines:
        local_ref, local_sha, remote_ref, remote_sha = line.rsplit(" ", 3)
        check_ref(repo, rules, remote_ref, local_sha, remote_sha)
        if not zero(remote_sha) and repo.git("cat-file", "-e", remote_sha + "^{commit}")[0] == 0:
            have.append(remote_sha)
        if not zero(local_sha):
            sent.append(local_sha)
            if zero(remote_sha):
                new_refs.append(remote_ref)
            code, commit = repo.git("rev-parse", "--verify", "-q", local_sha + "^{commit}")
            if code != 0:
                raise Refuse(f"'{local_ref}' is not a commit, so what it would publish cannot be checked.")
            tips.append(commit.strip())
    if tips and not (tracked and have):
        # a target that holds none of the pushed branches may not be the repo the tracking refs describe (set-url from
        # a private to a new public repo): then only what it lists itself counts
        if not have:
            tracked = []
        listed = advertised(repo, url)
        if behind(repo, listed):
            # judging now would report old commits, and advise rewriting them
            raise Refuse("the target has commits this clone lacks; run git fetch and push again.")
        have += [sha for sha, _ in listed]
    commits, stray = check_commits(repo, found[0], tips, tracked, have)
    if sent:
        try:
            check_content(repo, name, url, new_refs, sent, commits)
        except Refuse as e:
            if not stray:
                raise
            raise Refuse(f"{e}\nAlso, commit {stray[0][:12]} adds a file or directory at the repo root that is not on "
                         f"the allowlist in {PATH} (name withheld).")
    if stray:
        raise Refuse(f"commit {stray[0][:12]} adds {', '.join(map(repr, stray[1]))} at the repo root, which is not on "
                     f"the allowlist in {PATH}. Rewrite the commit so it never contains it (a later deletion still "
                     "publishes it), or have the allowlist changed first.")


def main(argv):
    data = sys.stdin.buffer.read()
    try:
        check(argv[0], argv[1], data.decode("utf-8", "surrogateescape").splitlines())
    except Refuse as e:
        print(f"Blocked by botvaerk-guard (pre-push): {e}", file=sys.stderr)
        return 1
    local = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pre-push.local")
    if os.path.isfile(local) and os.access(local, os.X_OK):
        cmd = ["sh", local] if os.name == "nt" else [local]
        return subprocess.run(cmd + argv, input=data).returncode
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
