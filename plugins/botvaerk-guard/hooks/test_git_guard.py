"""Tests for git_guard.py. Run: python3 test_git_guard.py"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "git_guard.py")


def git(cwd, *args):
    subprocess.run(["git", "-C", cwd, *args], check=True, capture_output=True)


class GitGuard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.main = os.path.join(cls.tmp.name, "repo")      # main checkout, on main
        cls.wt = os.path.join(cls.tmp.name, "repo-topic")  # worktree, on claude/fix-1-x
        cls.bad = os.path.join(cls.tmp.name, "repo-bad")
        os.makedirs(cls.main)
        git(cls.main, "init", "-q", "-b", "main")
        git(cls.main, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "init")
        git(cls.main, "worktree", "add", "-q", cls.wt, "-b", "claude/fix-1-x")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_hook(self, cmd, cwd=None, project_dir=None):
        cwd = cwd or self.main
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
        env["CLAUDE_PROJECT_DIR"] = project_dir or self.tmp.name  # no config here: defaults
        data = json.dumps({"tool_input": {"command": cmd}, "cwd": cwd})
        return subprocess.run([sys.executable, HOOK], input=data, text=True, cwd=cwd, env=env,
                              capture_output=True).returncode

    def assertAllowed(self, cmd, cwd=None):
        self.assertEqual(self.run_hook(cmd, cwd), 0, cmd)

    def assertBlocked(self, cmd, cwd=None):
        self.assertEqual(self.run_hook(cmd, cwd), 2, cmd)

    # worktree commits are allowed while the main checkout is on main
    def test_commit_in_worktree_via_C(self):
        self.assertAllowed(f"git -C {self.wt} commit -m x")

    def test_commit_in_worktree_via_cd(self):
        self.assertAllowed(f"cd {self.wt} && git add -A && git commit -m x")

    def test_commit_in_worktree_relative_cd(self):
        self.assertAllowed("cd ../repo-topic && git commit -m x")

    def test_commit_when_session_cwd_is_worktree(self):
        self.assertAllowed("git commit -m x", cwd=self.wt)

    def test_push_worktree_branch(self):
        self.assertAllowed(f"git -C {self.wt} push -u origin claude/fix-1-x")
        self.assertAllowed(f"cd {self.wt} && git push")

    # main and release stay blocked in every case
    def test_push_badly_named_branch_blocked(self):
        git(self.main, "worktree", "add", "-q", self.bad, "-b", "claude/project-thread-abc123")
        self.assertBlocked(f"cd {self.bad} && git push")
        self.assertBlocked(f"git -C {self.bad} push -u origin HEAD")
        self.assertBlocked("git push -u origin claude/project-thread-abc123")
        self.assertBlocked(f"git -C {self.wt} push origin HEAD:claude/project-thread-abc123")

    def test_push_well_named_or_foreign_branch_allowed(self):
        self.assertAllowed("git push -u origin claude/fix-12-x")
        self.assertAllowed("git push -u origin chore-topic")
        self.assertAllowed("git push origin --delete claude/project-thread-abc123")
        self.assertAllowed("git push origin :claude/project-thread-abc123")

    def test_commit_on_main(self):
        self.assertBlocked("git commit -m x")
        self.assertBlocked(f"git -C {self.main} commit -m x", cwd=self.wt)
        self.assertBlocked(f"cd {self.main} && git commit -m x", cwd=self.wt)
        self.assertBlocked(f"cd {self.wt} && cd ../repo && git commit -m x")

    def test_push_to_protected_from_worktree(self):
        self.assertBlocked(f"git -C {self.wt} push origin main")
        self.assertBlocked(f"git -C {self.wt} push origin HEAD:release")
        self.assertBlocked(f"cd {self.wt} && git push origin claude/fix-1-x:refs/heads/main")

    def test_push_on_main(self):
        self.assertBlocked("git push")
        self.assertBlocked("git push origin HEAD")

    def test_unknown_dir_falls_back_to_session_dir(self):
        self.assertBlocked("cd $SOMEWHERE && git commit -m x")
        self.assertBlocked("git -C /does/not/exist commit -m x")

    def test_other_rules_unchanged(self):
        self.assertBlocked(f"git -C {self.wt} push --force")
        self.assertBlocked("gh pr merge 1 --squash")
        self.assertBlocked("git switch -c feature/x")
        self.assertAllowed("git switch -c claude/fix-12-y origin/main")

    def test_branch_type_must_be_allowed(self):
        self.assertBlocked("git switch -c claude/wip-y origin/main")

    def test_issue_number_rules(self):
        self.assertAllowed("git switch -c claude/feat-57-split-parser origin/main")
        self.assertAllowed("git switch -c claude/chore-bump-deps origin/main")
        self.assertAllowed("git switch -c claude/docs-3-readme origin/main")
        self.assertBlocked("git switch -c claude/feat-split-parser origin/main")
        self.assertBlocked("git switch -c claude/fix-typo origin/main")
        self.assertBlocked("git switch -c claude/feat-1-Bad_Topic origin/main")
        self.assertBlocked("git switch -c claude/feat-1-a--b origin/main")
        self.assertBlocked("git switch -c claude/feat-1-a/b origin/main")

    def test_config_overrides_defaults(self):
        with tempfile.TemporaryDirectory() as proj:
            os.makedirs(os.path.join(proj, ".botvaerk"))
            with open(os.path.join(proj, ".botvaerk", "config.json"), "w") as f:
                json.dump({"protected_branches": ["main", "trunk"], "branch_prefix": "bot/",
                           "allowed_types": ["feat"], "require_issue_types": []}, f)
            self.assertEqual(self.run_hook("git switch -c bot/feat-a", project_dir=proj), 0)
            self.assertEqual(self.run_hook("git switch -c claude/feat-a", project_dir=proj), 2)
            self.assertEqual(self.run_hook("git switch -c bot/fix-a", project_dir=proj), 2)
            with open(os.path.join(proj, ".botvaerk", "config.json"), "w") as f:
                json.dump({"allowed_types": ["feat", "chore"], "require_issue_types": ["chore"]}, f)
            self.assertEqual(self.run_hook("git switch -c claude/feat-a", project_dir=proj), 0)
            self.assertEqual(self.run_hook("git switch -c claude/chore-a", project_dir=proj), 2)
            self.assertEqual(self.run_hook("git switch -c claude/chore-4-a", project_dir=proj), 0)
            with open(os.path.join(proj, ".botvaerk", "config.json"), "w") as f:
                json.dump({"protected_branches": ["main", "trunk"]}, f)
            self.assertEqual(self.run_hook(f"git -C {self.wt} push origin trunk", project_dir=proj), 2)
            self.assertEqual(self.run_hook(f"git -C {self.wt} push origin release", project_dir=proj), 0)

    # globs in protected_branches (batch/*, rc/*) and every merge form
    def with_globs(self):
        proj = tempfile.TemporaryDirectory()
        self.addCleanup(proj.cleanup)
        os.makedirs(os.path.join(proj.name, ".botvaerk"))
        with open(os.path.join(proj.name, ".botvaerk", "config.json"), "w") as f:
            json.dump({"protected_branches": ["main", "release", "batch/*", "rc/*"]}, f)
        return proj.name

    def test_push_to_protected_globs(self):
        p = self.with_globs()
        blocked = [
            "git push origin batch/x", "git push origin HEAD:batch/x", "git push origin HEAD:refs/heads/batch/x",
            "git push https://github.com/o/r.git HEAD:batch/x", "git push git@github.com:o/r.git HEAD:rc/1",
            "git push origin +claude/feat-1-x:batch/x", "git push origin +HEAD:rc/2", "git push origin :batch/x",
            "git push --delete origin batch/x", "git push origin main", "bash -c 'git push origin HEAD:batch/x'",
        ]
        for cmd in blocked:
            self.assertEqual(self.run_hook(f"git -C {self.wt} {cmd[4:]}" if cmd.startswith("git ") else cmd,
                                           project_dir=p), 2, cmd)

    def test_push_own_branch_allowed_with_globs(self):
        p = self.with_globs()
        for cmd in ["git push -u origin claude/fix-1-x", "git push origin HEAD:claude/fix-1-x", "git push",
                    "git push origin HEAD", "git push -u origin claude/fix-1-x:claude/fix-1-x"]:
            self.assertEqual(self.run_hook(cmd, cwd=self.wt, project_dir=p), 0, cmd)

    def test_push_from_protected_glob_branch(self):
        p = self.with_globs()
        git(self.main, "branch", "batch/y")
        wt = os.path.join(self.tmp.name, "repo-batch")
        git(self.main, "worktree", "add", "-q", wt, "batch/y")
        for cmd in ["git push", "git push origin", "git push -u origin HEAD", "git commit -m x"]:
            self.assertEqual(self.run_hook(cmd, cwd=wt, project_dir=p), 2, cmd)

    def test_merge_forms_blocked(self):
        for cmd in [
            "gh pr merge 5 --squash", "gh -R o/r pr merge 5",
            "gh api -X PUT repos/o/r/pulls/5/merge", "gh api --method POST repos/o/r/pulls/5/merge",
            "gh api repos/o/r/pulls/5/merge -f merge_method=squash", "gh api repos/o/r/pulls/5/merge",
            "gh api -X DELETE repos/o/r/pulls/5/merge",
            "gh api -X POST repos/o/r/merges -f base=batch/x -f head=claude/fix-1-x",
            "gh api repos/o/r/merges -f base=batch/x -f head=claude/fix-1-x",
            "gh api graphql -f query='mutation { mergePullRequest(input:{pullRequestId:\"x\"}) { clientMutationId } }'",
            "curl -X PUT https://api.github.com/repos/o/r/pulls/5/merge",
            "curl --request PUT -H 'Authorization: token x' https://api.github.com/repos/o/r/pulls/5/merge",
            "curl -X POST -d '{}' https://api.github.com/repos/o/r/merges",
            "curl https://api.github.com/repos/o/r/pulls/5/merge",
            "wget --method=PUT https://api.github.com/repos/o/r/pulls/5/merge",
            "wget --post-data='{}' https://api.github.com/repos/o/r/merges",
            "bash -c 'curl -X PUT https://api.github.com/repos/o/r/pulls/5/merge'",
            "sh -c \"wget --method=POST https://api.github.com/repos/o/r/merges\"",
            "cd /tmp && curl -sS -X PUT https://api.github.com/repos/o/r/pulls/5/merge",
        ]:
            self.assertBlocked(cmd, cwd=self.wt)

    def test_non_merge_api_allowed(self):
        for cmd in ["gh api repos/o/r/pulls/5", "gh api repos/o/r/pulls/5/comments -f body=x",
                    "gh pr view 5", "curl https://api.github.com/repos/o/r/pulls/5",
                    "curl -X POST https://api.github.com/repos/o/r/issues/5/comments -d '{}'"]:
            self.assertAllowed(cmd, cwd=self.wt)

    def test_push_bypasses_blocked(self):
        p = self.with_globs()
        for cmd in ["push origin HEAD:heads/batch/x", "push origin HEAD:refs/heads/batch/x", "push origin HEAD:heads/main",
                    "push origin refs/heads/*:refs/heads/*", "push origin HEAD:refs/heads/batch/*", "push origin 'claude/*:batch/*'",
                    "push --all origin", "push --mirror origin", "push origin @:main", "push origin @:batch/x",
                    "push -uf origin claude/fix-1-x", "push -fu origin claude/fix-1-x", "push -f origin claude/fix-1-x",
                    "-c remote.origin.push=HEAD:batch/x push origin", "-c remote.origin.push=refs/heads/main push",
                    "-c remote.origin.push=+refs/heads/*:refs/heads/* push origin"]:
            self.assertEqual(self.run_hook(f"git -C {self.wt} {cmd}", project_dir=p), 2, cmd)

    def test_push_bypass_fixes_keep_own_pushes(self):
        p = self.with_globs()
        for cmd in ["git push -u origin claude/fix-1-x", "git push --force-with-lease origin claude/fix-1-x",
                    "git push -u --force-with-lease origin claude/fix-1-x", "git push origin @:claude/fix-1-x",
                    "git push origin HEAD:heads/claude/fix-1-x", "git -c user.name=x commit -m y",
                    "git -c remote.origin.push=HEAD:claude/fix-1-x push origin", "git push -o ci.skip origin claude/fix-1-x"]:
            self.assertEqual(self.run_hook(cmd, cwd=self.wt, project_dir=p), 0, cmd)

    def test_merge_bypasses_blocked(self):
        for cmd in [
            "gh pr -R o/r merge 5", "gh pr --repo=o/r merge 5", "gh pr --repo o/r merge 5", "gh pr -Ro/r merge 5",
            "gh api -p corsair repos/o/r/pulls/5/merge -X PUT", "gh api --preview x repos/o/r/pulls/5/merge",
            "gh api repositories/123/pulls/5/merge -X PUT", "gh api -X POST repositories/123/merges -f base=a",
            "curl -X PUT 'https://api.github.com/repos/o/r/pulls/{5,6}/merge'",
            "curl -X PUT 'https://api.github.com/repos/o/r/pulls/[5-6]/merge'",
            "curl -g -X PUT 'https://api.github.com/repos/o/r/{merges}'",
            "curl -X POST https://api.github.com/graphql -d '{\"query\":\"mutation{mergePullRequest(input:{})}\"}'",
            "wget --post-data='{\"query\":\"mutation{enablePullRequestAutoMerge(input:{})}\"}' https://api.github.com/graphql",
            "curl -X PUT https://api.github.com/repositories/1/pulls/5/merge",
            '"gh" pr merge 5', "'gh' pr merge 5", "gh\tpr\tmerge 5", "\\gh pr merge 5",
            "timeout 20 gh pr merge 5", "timeout -s KILL 20 gh pr merge 5", "echo 5 | xargs gh pr merge",
            "echo 5 | xargs -I{} gh pr merge {}", "eval 'gh pr merge 5'", "eval gh pr merge 5",
            "sudo timeout 5 curl -X PUT https://api.github.com/repos/o/r/pulls/5/merge",
        ]:
            self.assertBlocked(cmd, cwd=self.wt)

    def test_must_allow_cases(self):
        for cmd in ["git push -u origin claude/fix-1-x", "git commit -m x", "gh pr create --title t --body b",
                    "gh pr -R o/r view 5", "gh pr view 5", "timeout 20 git status", "echo hi | xargs echo",
                    "eval 'echo hi'", "gh api -p x repos/o/r/pulls/5", "curl https://api.github.com/repositories/1/pulls/5",
                    "curl 'https://api.github.com/repos/o/r/pulls/{5,6}'",
                    "curl -X POST https://api.github.com/graphql -d '{\"query\":\"{viewer{login}}\"}'"]:
            self.assertAllowed(cmd, cwd=self.wt)

TOOLKIT = os.path.abspath(os.path.join(os.path.dirname(HOOK), "..", "..", "..", "toolkit"))


class AreaClaim(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = os.path.join(self.tmp.name, "repo")
        os.makedirs(os.path.join(self.repo, ".github"))
        git(self.repo, "init", "-q", "-b", "claude/fix-1-x")
        self.owners("# area: api\n/api/ @a\n# area: web\n/web/ @a\n# area: notes (shared)\n/notes/ @a\n")

    def owners(self, text):
        with open(os.path.join(self.repo, ".github", "CODEOWNERS"), "w") as f:
            f.write(text)

    def claim(self, area="api"):
        with open(os.path.join(self.repo, ".git", "botvaerk-area"), "w") as f:
            f.write(area + "\n")

    def write(self, path, tool="Write", key="file_path", toolkit=TOOLKIT):
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_PROJECT_DIR", "BOTVAERK_TOOLKIT")}
        env["CLAUDE_PROJECT_DIR"] = self.tmp.name
        if toolkit:
            env["BOTVAERK_TOOLKIT"] = toolkit
        data = json.dumps({"tool_name": tool, "tool_input": {key: os.path.join(self.repo, path)}, "cwd": self.repo})
        r = subprocess.run([sys.executable, HOOK], input=data, text=True, env=env, capture_output=True)
        return r.returncode, r.stderr

    def test_outside_the_claim_is_refused(self):
        self.claim()
        for tool, key in (("Write", "file_path"), ("Edit", "file_path"), ("MultiEdit", "file_path"),
                          ("NotebookEdit", "notebook_path")):
            code, err = self.write("web/new/deep/x.py", tool, key)
            self.assertEqual(code, 2, tool)
            self.assertIn("web/new/deep/x.py is owned by area 'web'", err)
            self.assertIn("claimed 'api'", err)
            self.assertIn("own worktree and PR", err)
            self.assertIn("re-claim", err)

    def test_inside_shared_and_unowned_are_allowed(self):
        self.claim()
        for path in ("api/x.py", "notes/x.md", "loose.txt"):
            self.assertEqual(self.write(path), (0, ""), path)

    def test_without_a_claim_or_codeowners_or_repo(self):
        self.assertEqual(self.write("web/x.py"), (0, ""))
        self.claim()
        self.assertEqual(self.write(os.path.join(self.tmp.name, "elsewhere.py")), (0, ""))
        os.remove(os.path.join(self.repo, ".github", "CODEOWNERS"))
        self.assertEqual(self.write("web/x.py"), (0, ""))

    def test_without_a_toolkit_warns_and_allows(self):
        self.claim()
        code, err = self.write("web/x.py", toolkit=None)
        self.assertEqual(code, 0)
        self.assertIn("warning", err)

    def test_with_a_broken_toolkit_warns_in_one_line_and_allows(self):
        self.claim()
        toolkit = os.path.join(self.tmp.name, "toolkit")
        os.makedirs(os.path.join(toolkit, "botvaerk_checks"))
        open(os.path.join(toolkit, "botvaerk_checks", "__init__.py"), "w").close()
        for source in ("def broken(:\n", "raise RuntimeError('x')\n",
                       "def read_claim(where):\n    raise KeyError('x')\n"):
            with open(os.path.join(toolkit, "botvaerk_checks", "areas.py"), "w") as f:
                f.write(source)
            code, err = self.write("web/x.py", toolkit=toolkit)
            self.assertEqual(code, 0, source)
            self.assertEqual(len(err.splitlines()), 1, err)
            self.assertIn("warning", err)


if __name__ == "__main__":
    unittest.main()
