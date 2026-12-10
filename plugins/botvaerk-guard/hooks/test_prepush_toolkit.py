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
        subprocess.run(["git", "-C", cls.repo, "init", "-q", "-b", "claude/fix-x"], check=True)
        cls.tk = os.path.join(cls.tmp.name, "tk")
        pkg = os.path.join(cls.tk, "botvaerk_checks")
        os.makedirs(pkg)
        open(os.path.join(pkg, "__init__.py"), "w").close()
        with open(os.path.join(pkg, "__main__.py"), "w") as f:
            f.write("import os, sys\n"
                    "open(os.environ['STUB_LOG'], 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
                    "mode = os.environ.get('STUB_MODE', 'pass')\n"
                    "if mode == 'fail':\n    print('FAIL: stub finding'); sys.exit(1)\n"
                    "if mode == 'crash':\n    raise RuntimeError('boom')\n"
                    "if mode == 'exit70':\n    sys.exit(70)\n"
                    "if mode == 'unimpl':\n    sys.exit(2)\n"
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
        code, err, ran = self.run_hook("git push -u origin claude/fix-x", "fail")
        self.assertEqual(code, 2)
        self.assertIn("stub finding", err)
        self.assertEqual(ran, "run --event local --format md")

    def test_fail_blocks_pr_create(self):
        self.assertEqual(self.run_hook("gh pr create --title x", "fail")[0], 2)

    def test_pass_allows(self):
        code, err, ran = self.run_hook("git push origin claude/fix-x", "pass")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(ran)

    def test_toolkit_from_config_relative(self):
        self.assertEqual(self.run_hook("git push origin claude/fix-x", "fail", toolkit="config")[0], 2)

    def test_missing_toolkit_allows_with_warning(self):
        for tk in ("missing", "none"):
            code, err, ran = self.run_hook("git push origin claude/fix-x", "fail", toolkit=tk)
            self.assertEqual(code, 0)
            self.assertIn("warning", err)
            self.assertEqual(len(err.strip().splitlines()), 1)
            self.assertFalse(ran)

    def test_crash_allows_with_warning(self):
        for mode in ("crash", "unimpl", "exit70"):
            code, err, _ = self.run_hook("git push origin claude/fix-x", mode)
            self.assertEqual(code, 0, mode)
            self.assertIn("warning", err)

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


if __name__ == "__main__":
    unittest.main()
