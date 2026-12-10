import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_ci_green import CiGreen
from botvaerk_checks.context.fixture import FixtureContext


def run(runs):
    return CiGreen().run(FixtureContext({"check_runs": runs}))


def cr(name, status="completed", conclusion="success"):
    return {"name": name, "status": status, "conclusion": conclusion}


class CiGreenTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run([cr("a"), cr("b", conclusion="neutral"), cr("c", conclusion="skipped")]).status, Status.PASS)

    def test_fail_failure(self):
        r = run([cr("a"), cr("lint", conclusion="failure")])
        self.assertEqual(r.status, Status.FAIL)
        self.assertEqual(len(r.findings), 1)
        self.assertIn("lint", r.findings[0])

    def test_fail_in_progress(self):
        r = run([cr("slow", status="in_progress", conclusion=None)])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("slow", r.findings[0])

    def test_skip_no_runs(self):
        r = run([])
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])


class IgnoreTest(unittest.TestCase):
    def run_ignore(self, runs, ignore):
        cfg = {"params": {"build.ci-green": {"ignore": ignore}}}
        return CiGreen().run(FixtureContext({"check_runs": runs, "config": cfg}))

    def test_ignored_running_self_job_passes(self):
        r = self.run_ignore([cr("a"), cr("repo checks", status="in_progress", conclusion=None)], ["repo checks"])
        self.assertEqual(r.status, Status.PASS)

    def test_non_ignored_running_reports_still_running(self):
        r = self.run_ignore([cr("a"), cr("slow", status="queued", conclusion=None)], ["repo checks"])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("still running", r.findings[0])

    def test_default_ignores_nothing(self):
        r = run([cr("repo checks", status="in_progress", conclusion=None)])
        self.assertEqual(r.status, Status.FAIL)
