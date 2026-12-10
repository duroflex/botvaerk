import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_test_jobs_map import TestJobsMap
from botvaerk_checks.context.fixture import FixtureContext

JOBS = {"unit": ["unit-tests"], "e2e": ["e2e"]}


def run(runs, jobs=JOBS):
    cfg = {"params": {"build.test-jobs-map": {"test_jobs": jobs}}} if jobs is not None else {}
    return TestJobsMap().run(FixtureContext({"check_runs": runs, "config": cfg}))


def cr(name, conclusion="success"):
    return {"name": name, "status": "completed", "conclusion": conclusion}


class TestJobsMapTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run([cr("unit-tests"), cr("e2e")]).status, Status.PASS)

    def test_fail_missing(self):
        r = run([cr("unit-tests")])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("e2e", r.findings[0])

    def test_fail_red(self):
        r = run([cr("unit-tests", "failure"), cr("e2e")])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("unit-tests", r.findings[0])

    def test_skip_no_config(self):
        r = run([cr("unit-tests")], jobs=None)
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])


class SkippedNotGreenTest(unittest.TestCase):
    def test_skipped_job_fails(self):
        r = run([cr("unit-tests"), cr("e2e", "skipped")])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("e2e", r.findings[0])
