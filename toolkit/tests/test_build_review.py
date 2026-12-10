import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_review import Review
from botvaerk_checks.context.fixture import FixtureContext

PLAN = {"user": "bot", "body": "Built by: dev-agent"}


def run(comments):
    return Review().run(FixtureContext({"pr": {"head_ref": "x"}, "comments": comments}))


class ReviewTest(unittest.TestCase):
    def test_pass_reviewed_by(self):
        self.assertEqual(run([PLAN, {"user": "rev", "body": "### Review\nReviewed by: fresh-agent\nok"}]).status, Status.PASS)

    def test_pass_comment_user(self):
        self.assertEqual(run([PLAN, {"user": "reviewer", "body": "### Review\nok"}]).status, Status.PASS)

    def test_fail_missing(self):
        self.assertEqual(run([PLAN]).status, Status.FAIL)

    def test_fail_same_reviewer(self):
        r = run([PLAN, {"user": "x", "body": "### Review\nReviewed by: Dev-Agent"}])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("differ", r.findings[0])

    def test_skip_no_builder(self):
        r = run([{"user": "a", "body": "### Review"}])
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])

    def test_fail_same_login_despite_reviewed_by(self):
        r = run([PLAN, {"user": "bot", "body": "### Review\nReviewed by: fresh-agent"}])
        self.assertEqual(r.status, Status.FAIL)

    def test_fail_no_line_same_login_different_hat(self):
        self.assertEqual(run([PLAN, {"user": "BOT", "body": "### Review\nok"}]).status, Status.FAIL)

    def test_fail_parenthetical_equals_builder(self):
        c = [{"user": "bot", "body": "Built by: sonnet-1"}, {"user": "rev", "body": "### Review\nReviewed by: Sonnet-1 (fresh)"}]
        self.assertEqual(run(c).status, Status.FAIL)
