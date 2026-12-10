import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_plan import Plan
from botvaerk_checks.context.fixture import FixtureContext


def run(comments, created_at=None):
    pr = {"head_ref": "claude/feat-1-x", "body": ""}
    if created_at:
        pr["created_at"] = created_at
    return Plan().run(FixtureContext({"pr": pr, "comments": comments}))


class PlanTest(unittest.TestCase):
    def test_pass(self):
        c = [{"user": "a", "body": "Plan\nBuilt by: dev-agent", "created_at": "2026-01-01T10:00:00Z"}]
        self.assertEqual(run(c, "2026-01-01T11:00:00Z").status, Status.PASS)

    def test_pass_presence_only(self):
        self.assertEqual(run([{"body": "Built by: x"}]).status, Status.PASS)

    def test_fail_missing(self):
        self.assertEqual(run([{"body": "hello"}]).status, Status.FAIL)

    def test_fail_after_pr(self):
        c = [{"body": "Built by: x", "created_at": "2026-01-02T00:00:00Z"}]
        self.assertEqual(run(c, "2026-01-01T00:00:00Z").status, Status.FAIL)

    def test_skip_no_pr(self):
        r = Plan().run(FixtureContext())
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])
