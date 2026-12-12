import json
import os
import tempfile
import unittest

from botvaerk_checks import runner

from .helpers import cli, cli3, fixture_file, pr

CHECK = '''
from botvaerk_checks.api import Result, Status
class C:
    id = "%s"; owner = %s; stage = "any"; events = frozenset({"pr", "local"}); requires = frozenset()
    def run(self, ctx): %s
CHECKS = [C()]
'''


class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.none = os.path.join(self.d, "none")  # nonexistent project dir

    def project(self, cid, body="return Result(self.id, Status.PASS)", name="p.py", owner='"qa"'):
        pd = os.path.join(self.d, "proj")
        os.makedirs(pd, exist_ok=True)
        with open(os.path.join(pd, name), "w") as f:
            f.write(CHECK % (cid, owner, body))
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
        args = ["--project-checks", self.none, "run", "--event", "local", "--only", "build.pr-closes"]
        self.assertEqual(cli(*args, "--fixture", ok)[0], 0)
        self.assertEqual(cli(*args, "--fixture", bad)[0], 1)
        self.assertEqual(cli(*args, "--context", "github")[0], 2)

    def test_outputs(self):
        f = fixture_file(self.d, pr("claude/feat-1-x", ""))
        args = ["--project-checks", self.none, "run", "--event", "local", "--only", "build.pr-closes", "--fixture", f]
        _, md = cli(*args)
        self.assertIn("| build.pr-closes | developer | FAIL |", md)
        _, js = cli(*args, "--format", "json")
        self.assertEqual(json.loads(js)[0]["status"], "FAIL")

    def test_summary_file(self):
        f = fixture_file(self.d, pr("claude/feat-1-x", "Closes #1"))
        s = os.path.join(self.d, "summary.md")
        os.environ["GITHUB_STEP_SUMMARY"] = s
        try:
            cli("--project-checks", self.none, "run", "--event", "local", "--fixture", f)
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

    def test_project_check_owner_is_enforced(self):
        for owner in ("None", '""', '"wizard"'):
            rc, _, err = cli3("--project-checks", self.project("project.mine", owner=owner), "list")
            self.assertEqual(rc, 2, owner)
            self.assertIn("owner", err)
            self.assertIn("project.mine", err)
        rc, out = cli("--project-checks", self.project("project.mine", owner='"architect"'), "list")
        self.assertEqual(rc, 0)
        self.assertIn("project.mine\tany\tarchitect", out)

    def test_project_check_without_owner_attribute_is_error(self):
        pd = self.project("project.mine")
        with open(os.path.join(pd, "p.py")) as f:
            src = f.read().replace('owner = "qa"; ', "")
        with open(os.path.join(pd, "p.py"), "w") as f:
            f.write(src)
        rc, _, err = cli3("--project-checks", pd, "list")
        self.assertEqual(rc, 2)
        self.assertIn("owner", err)

    def test_builtin_checks_all_have_valid_owner(self):
        from botvaerk_checks import roles
        for c in runner.discover(self.none):
            self.assertIn(c.owner, roles.ROLE_IDS, c.id)

    def test_crash_becomes_fail(self):
        pd = self.project("project.boom", "raise ValueError('x')")
        f = fixture_file(self.d, {})
        rc, out = cli("--project-checks", pd, "run", "--event", "local", "--only", "project.boom", "--fixture", f)
        self.assertEqual(rc, 1)
        self.assertIn("check crashed: ValueError: x", out)

    def test_skip_without_reason_fails(self):
        pd = self.project("project.mute", "return Result(self.id, Status.SKIP)")
        f = fixture_file(self.d, {})
        rc, _ = cli("--project-checks", pd, "run", "--event", "local", "--only", "project.mute", "--fixture", f)
        self.assertEqual(rc, 1)

    def run_args(self, *extra, pd=None):
        return ["--project-checks", pd or self.none, "run", *extra]

    def test_zero_selected_is_error(self):
        f = fixture_file(self.d, pr("claude/feat-1-x", ""))
        for extra in (["--stage", "nonexistent"], ["--only", "other.id"]):
            args = ["--event", "pr", *extra] if extra[0] != "--event" else extra
            rc, _, err = cli3(*self.run_args(*args, "--fixture", f))
            self.assertEqual(rc, 2, extra)
            self.assertTrue(err.startswith("error: "), err)

    def test_only_takes_a_comma_list(self):
        f = fixture_file(self.d, pr("claude/feat-1-x", "Closes #1"))
        rc, md = cli(*self.run_args("--event", "local", "--only", "build.branch-name,build.pr-closes", "--fixture", f))
        self.assertEqual(rc, 0)
        self.assertIn("| build.branch-name |", md)
        self.assertIn("| build.pr-closes |", md)
        self.assertNotIn("| build.pr-title |", md)
        rc, md = cli(*self.run_args("--event", "local", "--only", "build.pr-closes", "--fixture", f))
        self.assertNotIn("| build.branch-name |", md)

    def test_unknown_event_rejected(self):
        f = fixture_file(self.d, {})
        rc, _, err = cli3(*self.run_args("--event", "bogus", "--fixture", f))
        self.assertEqual(rc, 2)
        for ev in ("pr", "stage-move", "release", "weekly", "main-failure", "local"):
            self.assertIn(ev, err)

    def test_import_error_is_error(self):
        pd = os.path.join(self.d, "bad")
        os.makedirs(pd)
        with open(os.path.join(pd, "x.py"), "w") as f:
            f.write("raise RuntimeError('kaboom')\n")
        rc, _, err = cli3("--project-checks", pd, "list")
        self.assertEqual(rc, 2)
        self.assertTrue(err.startswith("error: "), err)
        self.assertIn("kaboom", err)
        self.assertNotIn("Traceback", err)

    def test_builtin_import_error_is_error(self):
        from unittest import mock
        with mock.patch("importlib.import_module", side_effect=ImportError("nope")):
            rc, _, err = cli3("--project-checks", self.none, "list")
        self.assertEqual(rc, 2)
        self.assertTrue(err.startswith("error: "), err)

    def test_missing_fixture_is_2(self):
        rc, _, err = cli3(*self.run_args("--event", "pr"))
        self.assertEqual(rc, 2)
        self.assertTrue(err.startswith("error: "), err)

    def test_non_object_fixture_is_2(self):
        for data in ([], "x", 3, None):
            f = fixture_file(self.d, data)
            rc, _, err = cli3(*self.run_args("--event", "local", "--fixture", f))
            self.assertEqual(rc, 2, data)
            self.assertIn("JSON object", err)


class HardeningTest(unittest.TestCase):
    def check(self, body, cid="any.x"):
        ns = {}
        exec("from botvaerk_checks.api import Result, Status\n"
             "class C:\n"
             f"    id = {cid!r}; stage = 'any'; events = frozenset({{'pr'}}); requires = frozenset()\n"
             f"    def run(self, ctx): {body}\n", ns)
        return ns["C"]()

    def run_one(self, body, cid="any.x"):
        from botvaerk_checks.context.fixture import FixtureContext
        return runner.run_check(self.check(body, cid), FixtureContext())

    def test_systemexit_is_fail_row(self):
        r = self.run_one("raise SystemExit(0)")
        self.assertEqual(r.status.value, "FAIL")
        self.assertIn("check crashed", r.findings[0])

    def test_keyboardinterrupt_propagates(self):
        with self.assertRaises(KeyboardInterrupt):
            self.run_one("raise KeyboardInterrupt()")

    def test_other_checks_still_run_after_systemexit(self):
        from botvaerk_checks.context.fixture import FixtureContext
        ctx = FixtureContext()
        rs = [runner.run_check(self.check("raise SystemExit(1)", "any.a"), ctx),
              runner.run_check(self.check("return Result(self.id, Status.PASS)", "any.b"), ctx)]
        self.assertEqual([r.status.value for r in rs], ["FAIL", "PASS"])

    def test_mismatched_check_id_fails(self):
        r = self.run_one("return Result('other.id', Status.PASS)")
        self.assertEqual(r.status.value, "FAIL")
        self.assertEqual(r.check_id, "any.x")
        self.assertIn("other.id", r.findings[0])

    def test_non_status_fails_and_report_does_not_traceback(self):
        from botvaerk_checks import report
        r = self.run_one("return Result(self.id, 'PASS')")
        self.assertEqual(r.status.value, "FAIL")
        self.assertIn("status", r.findings[0])
        report.markdown([r], {r.check_id: 'qa'}); report.as_json([r], {r.check_id: 'qa'})

    def test_report_survives_malformed_results(self):
        from botvaerk_checks import report
        from botvaerk_checks.api import Result
        bad = Result("a.b", "PASS", ("x",), None)
        report.markdown([bad], {'a.b': 'qa'}); report.as_json([bad], {'a.b': 'qa'})

