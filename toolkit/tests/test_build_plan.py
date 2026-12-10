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

    def test_fail_offset_after_pr(self):
        # 10:00+05:00 is 05:00Z, so it is before 06:00Z; 12:00+05:00 is 07:00Z, after.
        ok = [{"body": "Built by: x", "created_at": "2026-01-01T10:00:00+05:00"}]
        late = [{"body": "Built by: x", "created_at": "2026-01-01T12:00:00+05:00"}]
        self.assertEqual(run(ok, "2026-01-01T06:00:00Z").status, Status.PASS)
        self.assertEqual(run(late, "2026-01-01T06:00:00Z").status, Status.FAIL)

    def test_skip_no_pr(self):
        r = Plan().run(FixtureContext())
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])
