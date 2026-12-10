import json
import os
import tempfile
import unittest

from botvaerk_checks import runner

from .helpers import cli, fixture_file, pr

CHECK = '''
from botvaerk_checks.api import Result, Status
class C:
    id = "%s"; stage = "any"; events = frozenset({"pr"}); requires = frozenset()
    def run(self, ctx): %s
CHECKS = [C()]
'''


class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.none = os.path.join(self.d, "none")  # nonexistent project dir

    def project(self, cid, body="return Result(self.id, Status.PASS)", name="p.py"):
        pd = os.path.join(self.d, "proj")
        os.makedirs(pd, exist_ok=True)
        with open(os.path.join(pd, name), "w") as f:
            f.write(CHECK % (cid, body))
        return pd

    def test_list_and_explain(self):
        rc, out = cli("--project-checks", self.none, "list")
        self.assertEqual(rc, 0)
        self.assertIn("build.pr-closes", out)
        rc, out = cli("--project-checks", self.none, "explain", "build.pr-closes")
        self.assertEqual(rc, 0)
        for s in ("stage: build", "events: local, pr", "requires: pr", "closes exactly the issue"):
            self.assertIn(s, out)
        self.assertEqual(cli("--project-checks", self.none, "explain", "nope")[0], 2)

    def test_run_exit_codes(self):
        ok = fixture_file(self.d, pr("claude/feat-1-x", "Closes #1"), "ok.json")
        bad = fixture_file(self.d, pr("claude/feat-1-x", ""), "bad.json")
        args = ["--project-checks", self.none, "run", "--event", "pr"]
        self.assertEqual(cli(*args, "--fixture", ok)[0], 0)
        self.assertEqual(cli(*args, "--fixture", bad)[0], 1)
        self.assertEqual(cli(*args, "--fixture", bad, "--stage", "validate")[0], 0)
        self.assertEqual(cli(*args, "--fixture", bad, "--only", "other.id")[0], 0)
        self.assertEqual(cli(*args, "--context", "github")[0], 2)

    def test_outputs(self):
        f = fixture_file(self.d, pr("claude/feat-1-x", ""))
        args = ["--project-checks", self.none, "run", "--event", "pr", "--fixture", f]
        _, md = cli(*args)
        self.assertIn("| build.pr-closes | FAIL |", md)
        _, js = cli(*args, "--format", "json")
        self.assertEqual(json.loads(js)[0]["status"], "FAIL")

    def test_summary_file(self):
        f = fixture_file(self.d, pr("claude/feat-1-x", "Closes #1"))
        s = os.path.join(self.d, "summary.md")
        os.environ["GITHUB_STEP_SUMMARY"] = s
        try:
            cli("--project-checks", self.none, "run", "--event", "pr", "--fixture", f)
        finally:
            del os.environ["GITHUB_STEP_SUMMARY"]
        with open(s) as f:
            self.assertIn("build.pr-closes", f.read())

    def test_duplicate_id_fails(self):
        pd = self.project("build.pr-closes")
        self.assertEqual(cli("--project-checks", pd, "list")[0], 2)

    def test_project_prefix_rule(self):
        self.assertEqual(cli("--project-checks", self.project("build.mine"), "list")[0], 2)
        rc, out = cli("--project-checks", self.project("project.mine"), "list")
        self.assertEqual(rc, 0)
        self.assertIn("project.mine", out)

    def test_crash_becomes_fail(self):
        pd = self.project("project.boom", "raise ValueError('x')")
        f = fixture_file(self.d, {})
        rc, out = cli("--project-checks", pd, "run", "--event", "pr", "--only", "project.boom", "--fixture", f)
        self.assertEqual(rc, 1)
        self.assertIn("check crashed: ValueError: x", out)

    def test_skip_without_reason_fails(self):
        pd = self.project("project.mute", "return Result(self.id, Status.SKIP)")
        f = fixture_file(self.d, {})
        rc, _ = cli("--project-checks", pd, "run", "--event", "pr", "--only", "project.mute", "--fixture", f)
        self.assertEqual(rc, 1)
