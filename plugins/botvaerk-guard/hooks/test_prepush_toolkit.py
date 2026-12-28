"""Tests for the pre-push toolkit run in git_guard.py. Run: python3 test_prepush_toolkit.py"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "git_guard.py")


class PrePushToolkit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.repo = os.path.join(cls.tmp.name, "repo")
        os.makedirs(cls.repo)
        subprocess.run(["git", "-C", cls.repo, "init", "-q", "-b", "claude/fix-1-x"], check=True)
        cls.tk = os.path.join(cls.tmp.name, "tk")
        pkg = os.path.join(cls.tk, "botvaerk_checks")
        os.makedirs(pkg)
        open(os.path.join(pkg, "__init__.py"), "w").close()
        with open(os.path.join(pkg, "__main__.py"), "w") as f:
            f.write("import os, sys\n"
                    "open(os.environ['STUB_LOG'], 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
                    "mode = os.environ.get('STUB_MODE', 'pass')\n"
                    "if mode.startswith('failin:') and os.getcwd().endswith(mode.split(':')[1]):\n    print('FAIL: stub finding'); sys.exit(1)\n"
                    "if mode == 'fail':\n    print('FAIL: stub finding'); sys.exit(1)\n"
                    "if mode == 'crash':\n    raise RuntimeError('boom')\n"
                    "if mode == 'exit70':\n    sys.exit(70)\n"
                    "if mode == 'unimpl':\n    print('usage: x', file=sys.stderr); sys.exit(2)\n"
                    "if mode == 'configerr':\n    print('error: cannot import project check x', file=sys.stderr); sys.exit(2)\n"
                    "if mode == 'tb1':\n    print('Traceback (most recent call last):\\n  boom', file=sys.stderr); sys.exit(1)\n"
                    "if mode == 'tb2':\n    print('error: x\\nTraceback (most recent call last):', file=sys.stderr); sys.exit(2)\n"
                    "print('ok')\n")
        cls.log = os.path.join(cls.tmp.name, "calls.log")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_hook(self, cmd, mode="pass", toolkit="env"):
        if os.path.exists(self.log):
            os.remove(self.log)
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_PROJECT_DIR", "BOTVAERK_TOOLKIT")}
        env.update(STUB_MODE=mode, STUB_LOG=self.log, CLAUDE_PROJECT_DIR=self.tmp.name)
        cfg = os.path.join(self.tmp.name, ".botvaerk")
        os.makedirs(cfg, exist_ok=True)
        conf = {}
        if toolkit == "env":
            env["BOTVAERK_TOOLKIT"] = self.tk
        elif toolkit == "config":
            conf["toolkit_path"] = "tk"
        elif toolkit == "missing":
            env["BOTVAERK_TOOLKIT"] = os.path.join(self.tmp.name, "nope")
        with open(os.path.join(cfg, "config.json"), "w") as f:
            json.dump(conf, f)
        data = json.dumps({"tool_input": {"command": cmd}, "cwd": self.repo})
        r = subprocess.run([sys.executable, HOOK], input=data, text=True, cwd=self.repo, env=env, capture_output=True)
        ran = os.path.exists(self.log) and open(self.log).read().strip()
        return r.returncode, r.stderr, ran

    def test_fail_blocks_push(self):
        code, err, ran = self.run_hook("git push -u origin claude/fix-1-x", "fail")
        self.assertEqual(code, 2)
        self.assertIn("stub finding", err)
        self.assertEqual(ran, "run --event local --format md --context local --base origin/main")

    def test_fail_blocks_pr_create(self):
        self.assertEqual(self.run_hook("gh pr create --title x", "fail")[0], 2)

    def test_pass_allows(self):
        code, err, ran = self.run_hook("git push origin claude/fix-1-x", "pass")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(ran)

    def test_toolkit_from_config_relative(self):
        self.assertEqual(self.run_hook("git push origin claude/fix-1-x", "fail", toolkit="config")[0], 2)

    def test_missing_toolkit_allows_with_warning(self):
        for tk in ("missing", "none"):
            code, err, ran = self.run_hook("git push origin claude/fix-1-x", "fail", toolkit=tk)
            self.assertEqual(code, 0)
            self.assertIn("warning", err)
            self.assertEqual(len(err.strip().splitlines()), 1)
            self.assertFalse(ran)

    def test_crash_allows_with_warning(self):
        for mode in ("crash", "unimpl", "exit70"):
            code, err, _ = self.run_hook("git push origin claude/fix-1-x", mode)
            self.assertEqual(code, 0, mode)
            self.assertIn("warning", err)

    def test_engine_error_blocks(self):
        code, err, _ = self.run_hook("git push origin claude/fix-1-x", "configerr")
        self.assertEqual(code, 2)
        self.assertIn("error: cannot import project check", err)

    def test_traceback_fails_open(self):
        for mode in ("tb1", "tb2"):
            code, err, _ = self.run_hook("git push origin claude/fix-1-x", mode)
            self.assertEqual(code, 0, mode)
            self.assertIn("warning", err)

    def test_python_missing_fails_open(self):
        import unittest.mock as m
        sys.path.insert(0, os.path.dirname(HOOK))
        import git_guard
        with m.patch.object(git_guard, "toolkit_dir", return_value=self.tk), \
                m.patch.object(git_guard.subprocess, "run", side_effect=FileNotFoundError("python")):
            git_guard.run_toolkit(self.repo)  # must not raise or exit

    def test_command_forms_run_toolkit(self):
        for cmd in ("git --no-pager push origin claude/fix-1-x", "command git push origin claude/fix-1-x",
                    "bash -c 'git push origin claude/fix-1-x'", "sh -lc \"cd . && git push origin claude/fix-1-x\"",
                    "gh -R o/r pr create --title x", "gh --repo o/r pr create",
                    "gh api -X POST repos/o/r/pulls -f title=x", "gh api --method POST /repos/o/r/pulls",
                    "gh api repos/o/r/pulls -f title=x", "env FOO=1 git push origin claude/fix-1-x",
                    "git -c a=b push origin claude/fix-1-x", "git push origin claude/fix-1-x 2>&1 | tail"):
            self.assertEqual(self.run_hook(cmd, "fail")[0], 2, cmd)
        for cmd in ("gh api repos/o/r/pulls", "gh api -X GET repos/o/r/pulls", "bash -c 'git status'",
                    "echo 'git push'", "gh -R o/r pr view 1"):
            code, _, ran = self.run_hook(cmd, "fail")
            self.assertEqual((code, bool(ran)), (0, False), cmd)

    def test_blocks_hidden_in_wrappers(self):
        self.assertEqual(self.run_hook("bash -c 'git push origin main'")[0], 2)
        self.assertEqual(self.run_hook("command git --no-pager push --force origin claude/fix-1-x")[0], 2)
        self.assertEqual(self.run_hook("gh -R o/r pr merge 3")[0], 2)
        self.assertEqual(self.run_hook("gh api -X PUT repos/o/r/pulls/3/merge")[0], 2)

    def test_every_push_in_compound_runs_in_its_own_dir(self):
        wt2 = os.path.join(self.tmp.name, "wt2")
        os.makedirs(wt2, exist_ok=True)
        subprocess.run(["git", "-C", wt2, "init", "-q", "-b", "claude/fix-2-y"], check=True)
        code, _, ran = self.run_hook("git push origin claude/fix-1-x && cd ../wt2 && git push origin claude/fix-2-y", "pass")
        self.assertEqual(code, 0)
        self.assertEqual(len(ran.splitlines()), 2)
        # a failing second push is caught too (stub fails only when cwd is wt2)
        code, _, _ = self.run_hook("git push origin claude/fix-1-x && cd ../wt2 && git push origin claude/fix-2-y", "failin:wt2")
        self.assertEqual(code, 2)

    def test_pr_body_passed(self):
        code, _, ran = self.run_hook("gh pr create --title x --body 'Closes #1'", "pass")
        self.assertEqual(code, 0)
        self.assertIn("--body-file", ran)

    def test_existing_block_wins_and_skips_toolkit(self):
        code, _, ran = self.run_hook("git push origin main", "pass")
        self.assertEqual(code, 2)
        self.assertFalse(ran)

    def test_non_push_commands_never_run_toolkit(self):
        for cmd in ("git status", "git commit -m x", "git fetch origin", "gh pr view 1", "ls", "git log --oneline"):
            code, err, ran = self.run_hook(cmd, "fail")
            self.assertEqual(code, 0, cmd)
            self.assertFalse(ran, cmd)
            self.assertEqual(err, "", cmd)

class PrePushAreaClaim(unittest.TestCase):
    """With the real toolkit: the run before a push includes build.area-claim."""

    def test_a_change_outside_the_claim_blocks_the_push(self):
        with tempfile.TemporaryDirectory() as repo:
            def git(*args):
                subprocess.run(["git", "-C", repo, "-c", "user.email=t@t", "-c", "user.name=t", *args], check=True,
                               capture_output=True)

            def commit(path, text):
                os.makedirs(os.path.join(repo, os.path.dirname(path)), exist_ok=True)
                with open(os.path.join(repo, path), "w") as f:
                    f.write(text)
                git("add", "-A")
                git("commit", "-q", "-m", "x")

            git("init", "-q", "-b", "claude/fix-1-x")
            commit("CODEOWNERS", "# area: api\n/api/ @a\n# area: web\n/web/ @a\n")
            git("update-ref", "refs/remotes/origin/main", "HEAD")
            commit("web/x.py", "x = 1\n")
            with open(os.path.join(repo, ".git", "botvaerk-area"), "w") as f:
                f.write("api\n")
            env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
            env.update(CLAUDE_PROJECT_DIR=repo, BOTVAERK_TOOLKIT=os.path.abspath(
                os.path.join(os.path.dirname(HOOK), "..", "..", "..", "toolkit")))
            data = json.dumps({"tool_input": {"command": "git push origin claude/fix-1-x"}, "cwd": repo})
            r = subprocess.run([sys.executable, HOOK], input=data, text=True, cwd=repo, env=env, capture_output=True)
            self.assertEqual(r.returncode, 2, r.stderr)
            self.assertIn("web/x.py -> web", r.stderr)


if __name__ == "__main__":
    unittest.main()
