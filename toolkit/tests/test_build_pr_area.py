import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_pr_area import PrArea
from botvaerk_checks.context.fixture import FixtureContext


def run(pr_labels, issue_labels, issue=True):
    d = {"pr": {"labels": pr_labels}}
    if issue:
        d["issue"] = {"number": 71, "labels": issue_labels}
    return PrArea().run(FixtureContext(d))


class PrAreaTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run(["area:toolkit", "x"], ["area:toolkit"]).status, Status.PASS)

    def test_fail(self):
        r = run(["area:docs"], ["area:toolkit"])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("area:toolkit", r.findings[0])

    def test_fail_multiple_area_labels(self):
        r = run(["area:toolkit", "area:docs"], ["area:toolkit"])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("area:docs", r.findings[0])

    def test_skip_no_issue(self):
        r = run([], [], issue=False)
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])

    def test_skip_issue_without_area(self):
        r = run(["area:docs"], ["bug"])
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])

    def test_skip_no_pr(self):
        self.assertEqual(PrArea().run(FixtureContext()).status, Status.SKIP)
