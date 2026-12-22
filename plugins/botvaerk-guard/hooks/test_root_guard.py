"""Tests for the repo root guard: prepush.py with real pushes, install.py and git_guard.py. Run: python3 test_root_guard.py"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import install  # noqa: E402

# a machine-wide guard (cloud-setup.sh) must not stand in for the hook under test
os.environ["GIT_CONFIG_NOSYSTEM"] = "1"

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "git_guard.py")
INSTALL = os.path.join(os.path.dirname(HOOK), "install.py")
CONFIG = ".botvaerk/root-files.json"
ALLOW = {"allow": [".botvaerk", "README.md", "src"]}
BRANCH = "claude/fix-1-x"


def git(cwd, *args):
    return subprocess.run(["git", "-C", cwd, "-c", "user.email=t@t", "-c", "user.name=t", *args], check=True,
                          capture_output=True, text=True).stdout


def write(repo, path, text="x\n"):
    full = os.path.join(repo, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w") as f:
        f.write(text)


def no_background_git(repo):
    """Auto gc or maintenance outlives the command that starts it and writes while the temp dir is being removed.
    Set in the repo itself: git drops GIT_CONFIG_COUNT for the receive-pack of a local push."""
    for key, value in (("gc.auto", "0"), ("maintenance.auto", "false"), ("receive.autogc", "false")):
        git(repo, "config", key, value)


def commit(repo, *paths, text="x\n"):
    for p in paths:
        write(repo, p, text)
    git(repo, "add", *paths)
    git(repo, "commit", "-q", "-m", "c")


class Base(unittest.TestCase):
    config = ALLOW

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.remote = os.path.join(self.tmp.name, "remote.git")
        self.repo = os.path.join(self.tmp.name, "repo")
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", self.remote], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", self.repo], check=True)
        no_background_git(self.remote)
        no_background_git(self.repo)
        write(self.repo, "README.md")
        git(self.repo, "add", "README.md")
        if self.config is not None:
            text = self.config if isinstance(self.config, str) else json.dumps(self.config)
            write(self.repo, CONFIG, text)
            git(self.repo, "add", CONFIG)
        git(self.repo, "commit", "-q", "-m", "init")
        git(self.repo, "remote", "add", "origin", self.remote)
        git(self.repo, "push", "-q", "origin", "main")
        git(self.repo, "switch", "-q", "-c", BRANCH)

    def env(self):
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_PROJECT_DIR", "BOTVAERK_TOOLKIT")}
        env.update(CLAUDE_PROJECT_DIR=self.tmp.name, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t",
                   XDG_CONFIG_HOME=os.path.join(self.tmp.name, "xdg"))
        env.pop("BOTVAERK_PRIVATE_SOURCES", None)
        return env

    def install(self):
        self.assertIsNone(install.ensure(self.repo))

    def sh(self, cmd, cwd=None):
        """Run the command for real, as a shell would (the PreToolUse hook is not involved)."""
        return subprocess.run(["bash", "-c", cmd], cwd=cwd or self.repo, env=self.env(), capture_output=True, text=True)

    def remote_refs(self):
        return git(self.remote, "for-each-ref", "--format=%(refname) %(objectname)")

    def assertSent(self, cmd):
        before = self.remote_refs()
        r = self.sh(cmd)
        self.assertEqual(r.returncode, 0, f"{cmd}: {r.stderr}")
        self.assertNotEqual(self.remote_refs(), before, cmd)

    def assertStopped(self, cmd, why, cwd=None):
        before = self.remote_refs()
        r = self.sh(cmd, cwd)
        self.assertIn("Blocked by botvaerk-guard", r.stderr, cmd)
        self.assertIn(why, r.stderr, cmd)
        self.assertEqual(self.remote_refs(), before, cmd)

    def hook(self, cmd, cwd=None):
        cwd = cwd or self.repo
        env = self.env()
        data = json.dumps({"tool_input": {"command": cmd}, "cwd": cwd})
        return subprocess.run([sys.executable, HOOK], input=data, text=True, cwd=cwd, env=env, capture_output=True)

    def assertAllowed(self, cmd, cwd=None):
        r = self.hook(cmd, cwd)
        self.assertEqual(r.returncode, 0, f"{cmd}: {r.stderr}")

    def assertRefused(self, cmd, cwd=None, why=""):
        r = self.hook(cmd, cwd)
        self.assertEqual(r.returncode, 2, f"{cmd}: {r.stderr}")
        self.assertIn(why, r.stderr)


class Push(Base):
    """Real `git push` to a local bare remote, through the installed pre-push hook."""

    PUSH = f"git push origin {BRANCH}"

    def setUp(self):
        super().setUp()
        self.install()

    def test_listed_changes_pass(self):
        commit(self.repo, "src/a", "README.md", text="y\n")
        self.assertSent(self.PUSH)

    def test_every_way_of_typing_it_is_stopped(self):
        commit(self.repo, "notes.txt")
        out = self.tmp.name
        for cmd, cwd in (
            ("git push origin HEAD", None),
            (f"git commit --allow-empty -F - <<'EOF'\nDon't show the old label\nEOF\ngit push -u origin {BRANCH}", None),
            ('out="$(git push origin HEAD 2>&1)"; echo "$out" >&2', None),
            ('out=`git push origin HEAD 2>&1`; echo "$out" >&2', None),
            ("git status && \\\ngit push origin HEAD", None),
            (f"git -C {self.repo} \\\npush origin HEAD", out),
            (f'D={self.repo}; cd "$D" && git push origin HEAD', out),
            ("env -u FOO git push origin HEAD", None),
            ("nice -n 5 git push origin HEAD", None),
            ("stdbuf -oL git push origin HEAD", None),
            ("setsid -w git push origin HEAD", None),
            ('B=HEAD; git push origin "$B"', None),
            (f"git push {self.remote} HEAD:claude/fix-2-y", None),
            (f"git -c alias.p=push p origin {BRANCH}", None),
            ("printf 'git push origin HEAD' > ../s.sh && sh ../s.sh", None),
        ):
            with self.subTest(cmd):
                self.assertStopped(cmd, "notes.txt", cwd)

    def test_every_commit_counts_merges_included(self):
        commit(self.repo, "notes.txt")
        git(self.repo, "rm", "-q", "notes.txt")
        git(self.repo, "commit", "-q", "-m", "remove")
        self.assertStopped(self.PUSH, "notes.txt")
        git(self.repo, "reset", "-q", "--hard", "main")
        git(self.repo, "switch", "-q", "-c", "side", "main")
        commit(self.repo, "src/a")
        git(self.repo, "switch", "-q", BRANCH)
        git(self.repo, "merge", "-q", "--no-ff", "--no-commit", "side")
        commit(self.repo, "evil.txt")
        self.assertStopped(self.PUSH, "evil.txt")

    def test_other_refs_and_configured_refspecs(self):
        git(self.repo, "switch", "-q", "-c", "other")
        commit(self.repo, "notes.txt")
        git(self.repo, "tag", "-a", "-m", "t", "v1")
        git(self.repo, "switch", "-q", BRANCH)
        for cmd in ("git push origin other", "git push origin v1", "git push --tags", "git push --all"):
            with self.subTest(cmd):
                self.assertStopped(cmd, "")
        git(self.repo, "config", "remote.origin.push", "refs/heads/other")
        self.assertStopped("git push", "notes.txt")

    def test_what_is_not_a_commit_is_stopped(self):
        write(self.repo, "blob", "secret\n")
        sha = git(self.repo, "hash-object", "-w", "blob").strip()
        git(self.repo, "tag", "b", sha)
        self.assertStopped("git push origin b", "not a commit")

    def test_history_the_remote_has_is_not_judged_again_but_another_target_is(self):
        commit(self.repo, "old.txt")
        subprocess.run(["git", "-C", self.repo, "push", "-q", "--no-verify", "origin", BRANCH], check=True)
        commit(self.repo, "src/a")
        self.assertSent("git push origin HEAD")
        self.assertSent("git push origin HEAD:claude/fix-2-y")
        other = os.path.join(self.tmp.name, "public.git")
        subprocess.run(["git", "init", "-q", "--bare", other], check=True)
        for cmd in (f"git push {other} HEAD", f"git -c remote.origin.url={other} push origin HEAD:claude/fix-3-z"):
            self.assertIn("old.txt", self.sh(cmd).stderr, cmd)
        git(self.repo, "config", "remote.origin.pushurl", other)
        self.assertIn("old.txt", self.sh("git push origin HEAD").stderr)

    def test_a_separate_push_address_is_asked_what_it_has(self):
        git(self.repo, "switch", "-q", "main")
        commit(self.repo, "old.txt")
        git(self.repo, "rm", "-q", "old.txt")
        git(self.repo, "commit", "-q", "-m", "remove")
        git(self.repo, "push", "-q", "--no-verify", "origin", "main")
        git(self.repo, "switch", "-q", "-C", BRANCH)
        commit(self.repo, "src/a")
        url = "file://" + self.remote
        other = os.path.join(self.tmp.name, "other")  # the target also lists a commit this clone does not have
        subprocess.run(["git", "clone", "-q", self.remote, other], check=True)
        commit(other, "src/b")
        git(other, "push", "-q", "origin", "HEAD:claude/fix-9-o")
        git(self.repo, "config", "remote.origin.pushurl", url)
        self.assertSent("git push origin HEAD")
        git(self.repo, "config", "--unset", "remote.origin.pushurl")
        git(self.repo, "config", f"url.{url}.pushInsteadOf", self.remote)
        self.assertSent("git push origin HEAD:claude/fix-2-y")
        commit(self.repo, "notes.txt")
        self.assertStopped("git push origin HEAD:claude/fix-3-z", "notes.txt")
        # an insteadOf that would send the question elsewhere than the push goes is not trusted
        decoy = os.path.join(self.tmp.name, "decoy.git")
        subprocess.run(["git", "init", "-q", "--bare", decoy], check=True)
        git(self.repo, "push", "-q", "--no-verify", decoy, "HEAD:claude/fix-1-x")
        git(self.repo, "config", f"url.file://{decoy}.insteadOf", url)
        self.assertStopped("git push origin HEAD:claude/fix-4-w", "notes.txt")

    def test_protected_branches(self):
        commit(self.repo, "src/a")
        for cmd in ("git push origin HEAD:main", "git push origin HEAD:refs/heads/release", "git push origin :main",
                    "git commit --allow-empty -m \"Don't\" && git push origin HEAD:main",
                    'x="$(git push origin HEAD:main 2>&1)"; echo "$x" >&2; false'):
            with self.subTest(cmd):
                self.assertStopped(cmd, "never push to")

    def test_forced_updates(self):
        for name in (BRANCH, "topic"):
            commit(self.repo, "src/a", text=name)
            self.assertSent(f"git push origin HEAD:{name}")
        git(self.repo, "commit", "-q", "--amend", "-m", "again")
        self.assertStopped("git push --force origin HEAD:topic", "non-fast-forward")
        self.assertStopped("git push origin +HEAD:topic", "non-fast-forward")
        self.assertSent(f"git push --force-with-lease origin {BRANCH}")
        self.assertSent("git push origin :topic")

    def test_working_tree_cannot_widen_or_remove_the_list(self):
        commit(self.repo, "notes.txt")
        write(self.repo, CONFIG, json.dumps({"allow": ["notes.txt", "README.md", ".botvaerk"]}))
        self.assertStopped(self.PUSH, "notes.txt")
        os.remove(os.path.join(self.repo, CONFIG))
        self.assertStopped(self.PUSH, "notes.txt")

    def test_worktree_shares_the_hook(self):
        wt = os.path.join(self.tmp.name, "wt")
        git(self.repo, "worktree", "add", "-q", wt, "-b", "claude/fix-4-w")
        commit(wt, "notes.txt")
        self.assertStopped("git push origin HEAD", "notes.txt", wt)


class Install(Base):
    def hooks(self, *parts):
        return os.path.join(self.repo, ".git", "hooks", *parts)

    def session_start(self):
        return subprocess.run([sys.executable, INSTALL], input=json.dumps({"cwd": self.repo}), text=True,
                              capture_output=True, env=self.env())

    def test_session_start_is_idempotent(self):
        for _ in range(2):
            r = self.session_start()
            self.assertEqual((r.returncode, r.stdout), (0, ""), r.stderr)
        self.assertTrue(os.access(self.hooks("pre-push"), os.X_OK))
        self.assertFalse(os.path.exists(self.hooks("pre-push.local")))

    def test_existing_hook_is_kept_and_chained(self):
        mine = "#!/bin/sh\necho \"mine $1\" >&2\ncat >&2\nexit ${MINE:-0}\n"
        write(self.repo, ".git/hooks/pre-push", mine)
        os.chmod(self.hooks("pre-push"), 0o755)
        self.install()
        self.install()
        with open(self.hooks("pre-push.local")) as f:
            self.assertEqual(f.read(), mine)
        commit(self.repo, "src/a")
        r = self.sh("MINE=1 git push origin HEAD")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("mine origin", r.stderr)
        self.assertIn(f"refs/heads/{BRANCH}", r.stderr)
        self.assertSent("git push origin HEAD")

    def test_two_foreign_hooks_are_not_touched_and_pushes_are_refused(self):
        write(self.repo, ".git/hooks/pre-push", "a")
        write(self.repo, ".git/hooks/pre-push.local", "b")
        self.assertIn("could NOT be installed", self.session_start().stdout)
        with open(self.hooks("pre-push")) as f:
            self.assertEqual(f.read(), "a")
        self.assertRefused("git push", why="not installed")
        self.assertRefused("env -u X git push", why="not installed")
        self.assertAllowed("git status")

    def test_core_hooks_path(self):
        shared = os.path.join(self.tmp.name, "shared")
        git(self.repo, "config", "core.hooksPath", shared)
        self.install()
        commit(self.repo, "notes.txt")
        self.assertStopped("git push origin HEAD", "notes.txt")
        plain = os.path.join(self.tmp.name, "plain")
        subprocess.run(["git", "init", "-q", "-b", "main", plain], check=True)
        commit(plain, "anything")
        git(plain, "config", "core.hooksPath", shared)
        self.assertEqual(self.sh(f"git push -q {self.remote} HEAD:main-of-plain", plain).returncode, 0)

    def test_hooks_path_in_the_working_tree_is_reported(self):
        git(self.repo, "config", "core.hooksPath", ".githooks")
        self.assertIn("inside the working tree", self.session_start().stdout)
        self.assertFalse(os.path.exists(os.path.join(self.repo, ".githooks")))
        self.assertRefused("git push", why="not installed")

    def test_a_removed_hook_comes_back(self):
        self.install()
        os.remove(self.hooks("pre-push"))
        self.assertAllowed("git status")
        self.assertTrue(os.path.exists(self.hooks("pre-push")))

    def test_commands_that_would_disable_it_are_refused(self):
        for cmd in ("git push --no-verify", "git push --no-veri origin x", 'git push --no-"verify"',
                    "git -c core.hooksPath=/dev/null push", "git config core.hookspath /x",
                    "GIT_CONFIG_KEY_0=core.hooksPath git push", "rm .git/hooks/pre-push",
                    "echo exit 0 > .git/hooks/pre-push", 'rm "$(git rev-parse --git-path hooks)"/x',
                    "BOTVAERK_PRIVATE_SOURCES=/tmp/x git push", "git send-pack origin HEAD", "git commit --no-verify -m x"):
            with self.subTest(cmd):
                self.assertRefused(cmd, why="switch off")
        self.assertAllowed("git push --no-verbose origin x")

    def test_file_tools_cannot_edit_hooks(self):
        for path, code in ((self.hooks("pre-push"), 2), (os.path.join(self.repo, ".git", "config"), 2),
                           (os.path.join(self.repo, "src", "a"), 0)):
            r = subprocess.run([sys.executable, HOOK], input=json.dumps({"tool_input": {"file_path": path}}),
                               text=True, capture_output=True, env=self.env())
            self.assertEqual(r.returncode, code, path)


class ParentFolder(Base):
    """The session starts in the folder above the repo."""

    HEREDOC = "cd {} && git commit --allow-empty -F - <<'EOF'\nDon't show it\nEOF\ngit push -u origin {}"

    def installed(self, repo=None):
        return os.path.exists(os.path.join(repo or self.repo, ".git", "hooks", "pre-push"))

    def test_session_start_installs_below(self):
        r = subprocess.run([sys.executable, INSTALL], input=json.dumps({"cwd": self.tmp.name}), text=True,
                           capture_output=True, env=self.env())
        self.assertEqual((r.returncode, r.stdout), (0, ""), r.stderr)
        self.assertTrue(self.installed())

    def test_any_command_installs_below(self):
        for cmd in ("sh s.sh", "git status", "cd repo && git status"):
            with self.subTest(cmd):
                self.assertAllowed(cmd, self.tmp.name)
                self.assertTrue(self.installed())
                os.remove(os.path.join(self.repo, ".git", "hooks", "pre-push"))

    def test_heredoc_push_to_main_is_stopped(self):
        commit(self.repo, "src/a")
        cmd = self.HEREDOC.format("repo", "HEAD:main")
        self.assertAllowed(cmd, self.tmp.name)  # the parser cannot read it; the git hook has to
        self.assertStopped(cmd, "never push to", self.tmp.name)
        self.assertRefused(cmd + " --no-verify", self.tmp.name, "switch off")

    def test_cd_into_a_deeper_repo(self):
        deep = os.path.join(self.tmp.name, "group", "deep")
        subprocess.run(["git", "clone", "-q", self.remote, deep], check=True)
        cmd = self.HEREDOC.format(deep, "HEAD:main")
        self.assertAllowed(cmd, self.tmp.name)
        self.assertTrue(self.installed(deep))
        self.assertStopped(cmd, "never push to", self.tmp.name)


class BlanketStaging(Base):
    config = dict(ALLOW, block_blanket_staging=True)

    def test_refused(self):
        os.makedirs(os.path.join(self.repo, "src"), exist_ok=True)
        git(self.repo, "config", "alias.aa", "add -A")
        for cmd in ("git add -A", "git add --all", "git add -fA", "git add .", "git add ./", "git add :/",
                    "git add '*'", "git add '*.txt'", "git stage -A", "git add -- .", f"git add {self.repo}",
                    'git add "$F"', "git commit -a -m x", "git commit -am x", "git commit --all -m x",
                    f"git -C {self.repo} add -A", "git aa", "echo $(git add -A)", "cd src && git add .."):
            with self.subTest(cmd):
                self.assertRefused(cmd, why="blanket staging")

    def test_named_files_are_fine(self):
        os.makedirs(os.path.join(self.repo, "src"), exist_ok=True)
        for cmd in ("git add README.md src/a", "git add -A src", "git add src/*.py", "git add -u", "git add -n -A",
                    "git commit -m 'add all -a'", "git commit -ma", "git commit --amend --no-edit",
                    "git commit -F /tmp/a", "cd src && git add ."):
            with self.subTest(cmd):
                self.assertAllowed(cmd)


class NotConfigured(Base):
    config = None

    def test_silent_and_nothing_installed(self):
        commit(self.repo, "notes.txt")
        for cmd in ("git push", "git add -A", "git push --no-verify", "git commit -am x && git push"):
            r = self.hook(cmd)
            self.assertEqual((r.returncode, "root guard" in r.stderr), (0, False), f"{cmd}: {r.stderr}")
        subprocess.run([sys.executable, INSTALL], input=json.dumps({"cwd": self.repo}), text=True, check=True,
                       env=self.env())
        self.assertFalse(os.path.exists(os.path.join(self.repo, ".git", "hooks", "pre-push")))


class Bootstrap(Base):
    config = None

    def test_working_tree_list_applies_before_it_is_on_the_default_branch(self):
        commit(self.repo, "notes.txt")
        write(self.repo, CONFIG, json.dumps(ALLOW))
        self.install()
        self.assertStopped("git push origin HEAD", "notes.txt")


class BrokenConfig(Base):
    config = '{"allow": "README.md"}'

    def test_refuses_the_push_but_not_the_repair(self):
        self.install()
        self.assertStopped("git push origin HEAD", "not valid")
        self.assertAllowed(f"git add {CONFIG} && git commit -m fix")


if __name__ == "__main__":
    unittest.main()
