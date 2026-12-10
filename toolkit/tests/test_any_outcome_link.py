import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.any_outcome_link import OutcomeLink
from botvaerk_checks.context.fixture import FixtureContext


def run(body="", labels=(), parent=None, issue=True):
    d = {"issue": {"number": 5, "body": body, "labels": list(labels), "parent": parent}} if issue else {}
    return OutcomeLink().run(FixtureContext(d))


class OutcomeLinkTest(unittest.TestCase):
    def test_pass_body(self):
        self.assertEqual(run("x\nOutcome: #9\n", parent=9).status, Status.PASS)

    def test_pass_label(self):
        self.assertEqual(run(labels=["outcome:9"], parent=9).status, Status.PASS)

    def test_fail_wrong_parent(self):
        r = run("Outcome: #9", parent=3)
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("#9", r.findings[0])

    def test_fail_no_parent(self):
        self.assertEqual(run(labels=["outcome:9"]).status, Status.FAIL)

    def test_skip_no_outcome(self):
        r = run("nothing")
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])

    def test_skip_no_issue(self):
        self.assertEqual(run(issue=False).status, Status.SKIP)


class OutcomeTrailingTextTest(unittest.TestCase):
    def test_pass_trailing_text(self):
        self.assertEqual(run("Outcome: #5 (retention)", parent=5).status, Status.PASS)

    def test_fail_trailing_text_wrong_parent(self):
        self.assertEqual(run("Outcome: #5 (retention)", parent=2).status, Status.FAIL)
