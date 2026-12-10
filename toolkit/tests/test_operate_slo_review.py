import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.operate_slo_review import SloReview
from botvaerk_checks.context.fixture import FixtureContext

PROFILE = "## SLOs\n- availability 99.5%\n"


def run(created=None, profile=PROFILE, **params):
    comments = [] if created is None else [{"user": "b", "body": "### SLO review (2026-11)\n", "created_at": created, "url": "u"}]
    cfg = {"params": {"operate.slo-review": {"today": "2026-12-10", **params}}}
    return SloReview().run(FixtureContext({"comments": comments, "profile_text": profile, "config": cfg}))


class SloReviewTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run("2026-12-01T09:00:00Z").status, Status.PASS)

    def test_fail_old(self):
        r = run("2026-10-01T09:00:00Z")
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("days old", r.findings[0])

    def test_fail_none(self):
        self.assertEqual(run().status, Status.FAIL)

    def test_param_max_age(self):
        self.assertEqual(run("2026-12-01T09:00:00Z", max_age_days=5).status, Status.FAIL)

    def test_skip_no_slos(self):
        r = run("2026-12-01T09:00:00Z", profile="")
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])


class SloFutureTest(unittest.TestCase):
    def test_fail_future(self):
        r = run("2026-12-20T09:00:00Z")
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("future", r.findings[0])
