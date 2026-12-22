"""Tests for the repo root guard (root_guard.py through git_guard.py). Run: python3 test_root_guard.py"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "git_guard.py")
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

    def hook(self, cmd, cwd=None):
        cwd = cwd or self.repo
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_PROJECT_DIR", "BOTVAERK_TOOLKIT")}
        env["CLAUDE_PROJECT_DIR"] = self.tmp.name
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
    PUSH = f"git push origin {BRANCH}"

    def test_listed_changes_pass(self):
        commit(self.repo, "src/a", "README.md", text="y\n")
        for cmd in ("git push", self.PUSH, "git push -u origin HEAD", "git status && git push",
                    f"git add src && git push origin {BRANCH}", "git fetch origin main && git push"):
            self.assertAllowed(cmd)

    def test_every_form_of_push_is_refused(self):
        commit(self.repo, "notes.txt")
        outside = self.tmp.name
        for cmd, cwd in (
            ("git push", None), (self.PUSH, None), ("git push -u origin HEAD", None), ("git push origin @", None),
            (f"git push origin HEAD:refs/heads/{BRANCH}", None), (f"git push origin +{BRANCH}", None),
            ("git push --force-with-lease origin HEAD", None), (f"git push --repo=origin", None),
            (f"git push -o ci.skip origin {BRANCH}", None), (f"git push {self.remote} HEAD", None),
            (f"git -C {self.repo} push", outside), (f"cd {self.repo} && git push", outside),
            (f"git --git-dir={self.repo}/.git push origin HEAD", outside),
            (f"GIT_DIR={self.repo}/.git git push origin HEAD", outside),
            ("git --no-pager push", None), ("command git push", None), ("/usr/bin/git push", None),
            ("bash -c 'git push'", None), ("eval git push", None), ("if true; then git push; fi", None),
            ("true && git push 2>&1 | cat", None), ("git status; git push", None),
            (f"git -c alias.p=push p origin {BRANCH}", None),
        ):
            with self.subTest(cmd):
                self.assertRefused(cmd, cwd, "notes.txt")

    def test_configured_alias(self):
        commit(self.repo, "notes.txt")
        git(self.repo, "config", "alias.pp", "push origin")
        git(self.repo, "config", "alias.sh", "!git push")
        self.assertRefused("git pp HEAD", why="notes.txt")
        self.assertRefused("git sh", why="shell alias")

    def test_url_rewritten_on_the_command_line_is_checked_in_full(self):
        commit(self.repo, "old.txt")
        git(self.repo, "push", "-q", "origin", BRANCH)
        self.assertRefused("git -c remote.origin.url=/x push origin HEAD", why="old.txt")
        self.assertRefused("git -c url./x.insteadOf=/y push origin HEAD", why="old.txt")

    def test_every_commit_counts_not_only_the_tip(self):
        commit(self.repo, "notes.txt")
        git(self.repo, "rm", "-q", "notes.txt")
        git(self.repo, "commit", "-q", "-m", "remove")
        self.assertRefused(self.PUSH, why="notes.txt")

    def test_new_root_directory_and_merged_side_branch(self):
        git(self.repo, "switch", "-q", "-c", "side", "main")
        commit(self.repo, "scratch/a")
        git(self.repo, "switch", "-q", BRANCH)
        commit(self.repo, "src/b")
        git(self.repo, "merge", "-q", "--no-ff", "-m", "m", "side")
        self.assertRefused(self.PUSH, why="scratch")

    def test_entry_added_by_a_merge_commit_itself(self):
        git(self.repo, "switch", "-q", "-c", "side", "main")
        commit(self.repo, "src/a")
        git(self.repo, "switch", "-q", BRANCH)
        git(self.repo, "merge", "-q", "--no-ff", "--no-commit", "side")
        commit(self.repo, "evil.txt")
        self.assertRefused(self.PUSH, why="evil.txt")

    def test_other_refs(self):
        git(self.repo, "switch", "-q", "-c", "other")
        commit(self.repo, "notes.txt")
        git(self.repo, "tag", "v1")
        git(self.repo, "switch", "-q", BRANCH)
        self.assertAllowed(self.PUSH)
        for cmd in ("git push origin other", f"git push origin {BRANCH} other:claude/fix-2-y", "git push origin v1",
                    "git push origin tag v1", "git push --tags", "git push origin --tags",
                    "git -c push.default=matching push", "git push origin :"):
            with self.subTest(cmd):
                self.assertRefused(cmd, why="notes.txt")
        git(self.repo, "config", "remote.origin.push", "refs/heads/other")
        self.assertRefused("git push", why="notes.txt")

    def test_already_on_the_remote_or_deleting_is_fine(self):
        commit(self.repo, "old.txt")
        git(self.repo, "push", "-q", "origin", BRANCH)
        commit(self.repo, "src/a")
        for cmd in ("git push", "git push origin --delete claude/fix-9-z", "git push origin :claude/fix-9-z",
                    "git push -d origin claude/fix-9-z"):
            self.assertAllowed(cmd)

    def test_another_target_that_lacks_the_history_is_checked_in_full(self):
        commit(self.repo, "old.txt")
        git(self.repo, "push", "-q", "origin", BRANCH)
        other = os.path.join(self.tmp.name, "public.git")
        subprocess.run(["git", "init", "-q", "--bare", other], check=True)
        self.assertRefused(f"git push {other} HEAD", why="old.txt")
        git(self.repo, "remote", "add", "public", other)
        self.assertRefused("git push public HEAD", why="old.txt")
        git(self.repo, "config", "remote.origin.pushurl", other)
        self.assertRefused("git push origin HEAD", why="old.txt")

    def test_fails_closed(self):
        for cmd, why in (
            ("git commit --allow-empty -m x && git push", "git commit"),
            ("git reset --soft HEAD~1; git push", "git reset"),
            ("git switch main && git push", "git switch"),
            ("git branch -f x main && git push origin x", "git branch"),
            ("git config remote.origin.push x && git push", "git config"),
            ("git commit -m x && bash -c 'git push'", "git commit"),
            ("git push origin nosuchbranch", "cannot resolve"),
            ('git push origin "$BRANCH"', "variable"),
            ('cd "$DIR" && git push', "which directory"),
            ("git remote set-url origin /x && git push", "git remote"),
            ("git send-pack origin HEAD", "send-pack"),
            ("git subtree push --prefix=src origin x", "subtree"),
        ):
            with self.subTest(cmd):
                self.assertRefused(cmd, why=why)

    def test_working_tree_cannot_widen_or_remove_the_list(self):
        commit(self.repo, "notes.txt")
        write(self.repo, CONFIG, json.dumps({"allow": ["notes.txt", "README.md", ".botvaerk"]}))
        self.assertRefused(self.PUSH, why="notes.txt")
        os.remove(os.path.join(self.repo, CONFIG))
        self.assertRefused(self.PUSH, why="notes.txt")

    def test_staging_not_blocked_without_the_opt_in(self):
        for cmd in ("git add -A", "git add .", "git commit -am x"):
            self.assertAllowed(cmd)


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

    def test_silent(self):
        commit(self.repo, "notes.txt")
        for cmd in ("git push", "git add -A", "git add .", "git commit -am x && git push",
                    'git push origin "$B"', "git push origin nosuchbranch"):
            r = self.hook(cmd)
            self.assertEqual((r.returncode, "root guard" in r.stderr), (0, False), f"{cmd}: {r.stderr}")


class Bootstrap(Base):
    config = None

    def test_working_tree_list_applies_before_it_is_on_the_default_branch(self):
        commit(self.repo, "notes.txt")
        write(self.repo, CONFIG, json.dumps(ALLOW))
        self.assertRefused("git push", why="notes.txt")


class BrokenConfig(Base):
    config = '{"allow": "README.md"}'

    def test_refuses_the_push_but_not_the_repair(self):
        self.assertRefused("git push", why="not valid")
        self.assertAllowed(f"git add {CONFIG} && git commit -m fix")


if __name__ == "__main__":
    unittest.main()
