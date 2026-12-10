import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_review_stamps import ReviewStamps
from botvaerk_checks.context.fixture import FixtureContext

SEC = {"body": "### Security check\nPASS - no findings"}
COMP = {"body": "### Compliance check\nPASS"}


def run(comments):
    return ReviewStamps().run(FixtureContext({"pr": {"head_ref": "x"}, "comments": comments}))


class ReviewStampsTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run([SEC, COMP]).status, Status.PASS)

    def test_fail_missing(self):
        r = run([SEC])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("Compliance check", r.findings[0])

    def test_fail_no_verdict(self):
        self.assertEqual(run([SEC, {"body": "### Compliance check\nlooks fine"}]).status, Status.FAIL)

    def test_fail_verdict_fail(self):
        self.assertEqual(run([{"body": "### Security check\nFAIL: leaked key"}, COMP]).status, Status.FAIL)

    def test_fail_question_mark_verdict(self):
        self.assertEqual(run([{"body": "### Security check\nPASS? not run yet"}, COMP]).status, Status.FAIL)

    def test_pass_bullet_verdict(self):
        self.assertEqual(run([{"body": "### Security check\n- PASS: ok"}, COMP]).status, Status.PASS)

    def test_skip_no_pr(self):
        r = ReviewStamps().run(FixtureContext())
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])
