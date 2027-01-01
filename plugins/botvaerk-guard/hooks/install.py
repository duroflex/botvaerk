"""Install the botvaerk-guard pre-push hook (prepush.py, its content_guard.py and forge_github.py) in a repo with `.botvaerk/root-files.json`.

Runs at SessionStart, and git_guard.py calls it before every command, so a removed or outdated hook comes back. Both
cover the session folder, CLAUDE_PROJECT_DIR and the repos one level below them (a session may start above its repos).
Idempotent. Uses the hooks directory git uses (core.hooksPath included). An existing pre-push hook is never
overwritten: it is renamed to pre-push.local, which our hook runs afterwards. A hooks directory inside the working tree
(tracked files, e.g. .githooks or husky) is left alone and reported, and so is the machine-wide one of cloud-setup.sh
(../cloud-setup.sh), which already runs the guard.
"""
import json
import os
import sys

import content_guard
import forge_github
import prepush
import optin

MARKER = "# botvaerk-guard pre-push"
MACHINE = ".botvaerk-machine"  # in the hooks directory cloud-setup.sh set for the whole machine
WRAPPER = f"""#!/bin/sh
{MARKER}. Installed by the plugin; do not edit, put your own checks in pre-push.local.
dir=$(dirname "$0")
for py in python3 python; do
  command -v "$py" >/dev/null 2>&1 && exec "$py" -E -s "$dir/pre-push.botvaerk.py" "$@"  # isolated from the environment
done
echo "botvaerk-guard: python not found, push refused" >&2
exit 1
"""


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def write(path, text):
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.chmod(tmp, 0o755)
    os.replace(tmp, path)


def configured(where):
    """True when the repo at `where` has opted in (also when its list is broken)."""
    if not where or not os.path.isdir(where):
        return False
    try:
        return prepush.Repo(where).settings() is not None
    except prepush.Refuse:
        return True


def opted_in(dirs):
    """Those of `dirs` that are configured, without a git process per repo that is not."""
    skip = optin.without_list(dirs)
    return [d for d in dict.fromkeys(dirs) if d not in skip and configured(d)]


def ensure(where):
    """Make sure the hook is in place in the configured repo at `where`; None, or why it cannot be."""
    repo = prepush.Repo(where)
    try:
        code, top = repo.git("rev-parse", "--show-toplevel")
        if code != 0:
            return "not a work tree"
        top = top.strip()
        repo = prepush.Repo(top)
        hooks = os.path.realpath(os.path.join(top, repo.git("rev-parse", "--git-path", "hooks")[1].strip()))
        common = os.path.realpath(os.path.join(top, repo.git("rev-parse", "--git-common-dir")[1].strip()))
        inside = lambda parent: hooks == parent or hooks.startswith(parent + os.sep)
        if inside(os.path.realpath(top)) and not inside(common):
            return (f"git's hooks directory is inside the working tree ({hooks}, core.hooksPath); add a pre-push hook "
                    "there yourself or unset core.hooksPath")
        hook, script = os.path.join(hooks, "pre-push"), os.path.join(hooks, "pre-push.botvaerk.py")
        if os.path.exists(os.path.join(hooks, MACHINE)):  # already guarded, and not ours to write to
            if os.access(hook, os.X_OK):
                return None
            return f"the machine-wide hook {hook} is missing or not executable; run cloud-setup.sh again"
        source, content = read(prepush.__file__), read(content_guard.__file__)
        module = os.path.join(hooks, "content_guard.py")
        host, calls = os.path.join(hooks, "forge_github.py"), read(forge_github.__file__)
        current = read(hook)
        if current == WRAPPER and read(script) == source and read(module) == content and read(host) == calls and os.access(hook, os.X_OK):
            return None
        os.makedirs(hooks, exist_ok=True)
        if os.path.lexists(hook) and MARKER not in (current or ""):
            kept = hook + ".local"
            if os.path.lexists(kept):
                return f"both {hook} and {kept} exist and neither may be overwritten; merge them into pre-push.local"
            os.rename(hook, kept)
        write(host, calls)
        write(module, content)
        write(script, source)
        write(hook, WRAPPER)
    except (OSError, prepush.Refuse) as e:
        return f"{type(e).__name__}: {e}"
    return None


def repos(dirs):
    """Each of `dirs`, plus every repo or worktree one level below it."""
    found = []
    for d in filter(None, dirs):
        found.append(d)
        try:
            with os.scandir(d) as entries:
                found += sorted(e.path for e in entries if os.path.exists(os.path.join(e.path, ".git")))
        except OSError:
            pass
    return list(dict.fromkeys(found))


def sweep(dirs):
    """Install in every opted-in repo of repos(dirs); (repo, why) for each where it cannot be."""
    failed = []
    for where in opted_in(repos(dirs)):
        why = ensure(where)
        if why:
            failed.append((where, why))
    return failed


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        data = {}
    for where, why in sweep([data.get("cwd") or os.getcwd(), os.environ.get("CLAUDE_PROJECT_DIR")]):
        print(f"botvaerk-guard: the git pre-push hook could NOT be installed in {where}: {why}. "
              "Pushes are refused until it is.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
