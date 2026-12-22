"""Tests for optin.py: many repos below the session folder (#413). Run: python3 -m unittest"""

import os
import shutil
import subprocess
import unittest
from unittest import mock

import install
import optin
import root_guard
from test_root_guard import CONFIG, Base, commit, git, write


class ManyRepos(Base):
    """self.repo has not opted in; self.tmp.name is the session folder."""

    config = None

    def clone(self, name):
        path = os.path.join(self.tmp.name, name)
        subprocess.run(["git", "clone", "-q", self.remote, path], check=True)
        return path

    def opt_in_on_origin(self, repo):
        """The list is on origin/main only: not in the working tree."""
        git(repo, "switch", "-q", "-c", "claude/fix-2-list")
        commit(repo, CONFIG, text='{"allow": ["README.md"]}')
        git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(repo, "switch", "-q", "main")
        self.assertFalse(os.path.exists(os.path.join(repo, CONFIG)))

    def hooked(self):
        return [d for d in sorted(os.listdir(self.tmp.name))
                if os.path.exists(os.path.join(self.tmp.name, d, ".git", "hooks", "pre-push"))]

    def git_runs(self):
        """The subprocesses one command costs: every sweep and hook_check of the session folder."""
        real, runs = subprocess.run, []

        def spy(args, **kw):
            runs.append((args, kw.get("cwd")))
            return real(args, **kw)
        with mock.patch("subprocess.run", spy):
            install.sweep([self.tmp.name])
            root_guard.hook_check("git status", install.repos([self.tmp.name]))
        return runs

    def test_no_git_call_per_repo_when_none_has_the_list(self):
        self.clone("a")
        few = self.git_runs()
        others = [self.clone(f"r{i}") for i in range(8)]
        git(others[0], "pack-refs", "--all")
        git(others[1], "worktree", "add", "-q", os.path.join(self.tmp.name, "wt"), "-b", "claude/fix-3-wt")
        many = self.git_runs()
        self.assertEqual(len(many), len(few), many)
        below = {os.path.join(self.tmp.name, d) for d in os.listdir(self.tmp.name)}
        self.assertEqual([r for r in many if r[1] in below], [])
        self.assertEqual(self.hooked(), [])

    def test_a_repo_that_opts_in_later_gets_the_hook(self):
        a, b, c = self.clone("a"), self.clone("b"), self.clone("c")
        install.sweep([self.tmp.name])
        self.assertEqual(self.hooked(), [])
        self.opt_in_on_origin(a)
        write(b, CONFIG, '{"allow": []}')
        d = self.clone("d")
        self.opt_in_on_origin(d)
        install.sweep([self.tmp.name])
        self.assertEqual(self.hooked(), ["a", "b", "d"])
        self.assertEqual(optin.without_list([a, b, c, d]), {c})

    def test_however_the_repo_stores_it(self):
        packed, pointer, shared = self.clone("packed"), self.clone("pointer"), self.clone("shared")
        for repo in (packed, pointer):
            self.opt_in_on_origin(repo)
        git(packed, "pack-refs", "--all")
        git(packed, "gc", "-q")
        moved = os.path.join(self.tmp.name, "moved.git")
        shutil.move(os.path.join(pointer, ".git"), moved)
        write(pointer, ".git", "gitdir: ../moved.git\n")
        self.opt_in_on_origin(shared)
        wt = os.path.join(self.tmp.name, "wt")
        git(shared, "worktree", "add", "-q", wt, "-b", "claude/fix-3-wt")
        self.assertEqual(optin.without_list([packed, pointer, shared, wt]), set())

    def listed_on_one_ref(self, ref, name):
        """A clone where `ref` alone holds the list; the other refs of optin.REFS exist without it."""
        repo = self.clone(name)
        self.opt_in_on_origin(repo)
        listed = git(repo, "rev-parse", "refs/remotes/origin/main").strip()
        for other in ("main", "master"):
            git(repo, "update-ref", f"refs/remotes/origin/{other}", "main")
        if ref == "HEAD":  # through origin/HEAD to a third branch
            git(repo, "update-ref", "refs/remotes/origin/trunk", listed)
            git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
        else:  # origin/HEAD goes to a branch without the list
            git(repo, "update-ref", "refs/remotes/origin/trunk", "main")
            git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
            git(repo, "update-ref", f"refs/remotes/origin/{ref}", listed)
        return repo

    def assertOptedIn(self, ref):
        repo = self.listed_on_one_ref(ref, "one")
        self.assertEqual(optin.without_list([repo]), set())
        install.sweep([self.tmp.name])
        self.assertEqual(self.hooked(), ["one"])

    def test_list_only_on_origin_main(self):
        self.assertOptedIn("main")

    def test_list_only_on_origin_master(self):
        self.assertOptedIn("master")

    def test_list_only_through_origin_head(self):
        self.assertOptedIn("HEAD")

    def test_what_it_cannot_read_is_left_to_git(self):
        away, broken, gone, other = (self.clone(n) for n in ("away", "broken", "gone", "other"))
        tree = os.path.join(self.tmp.name, "tree")
        write(tree, CONFIG, '{"allow": []}')
        git(away, "config", "core.worktree", tree)
        write(broken, ".git/refs/remotes/origin/main", "nonsense\n")
        write(gone, ".git/refs/remotes/origin/main", "1" * 40 + "\n")
        self.assertEqual(optin.without_list([away, broken, gone, other, self.tmp.name]), {other})
        self.assertIn(away, install.opted_in([away, other]))


if __name__ == "__main__":
    unittest.main()
