import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_ready_means_ready import ReadyMeansReady
from botvaerk_checks.context.fixture import FixtureContext

PASS = {"created_at": "2026-01-01T00:00:02Z", "body": "### Gate: Validate → Deliver  (#1)\nVerdict: PASS\nChecked by: qa  (author was: developer)\n"}
FAIL = {"created_at": "2026-01-01T00:00:01Z", "body": "### Gate: Validate → Deliver  (#1)\nVerdict: FAIL\nChecked by: qa  (author was: developer)\n"}
OTHER = {"body": "### Gate: Build → Validate  (#1)\nVerdict: PASS\nChecked by: qa  (author was: developer)\n"}


def run(pr, comments=(), params=None):
    params = dict({"qa_gates": ["validate→deliver"]}, **(params or {}))  # the QA gate is opt-in
    cfg = {"params": {"build.ready-means-ready": params}} if params else None
    return ReadyMeansReady().run(FixtureContext({"pr": pr, "comments": list(comments), "config": cfg}))


class ReadyMeansReadyTest(unittest.TestCase):
    def test_ready_conflict_free_with_qa_pass(self):
        self.assertEqual(run({"draft": False, "mergeable": True}, [PASS]).status, Status.PASS)

    def test_draft_is_skipped(self):
        self.assertEqual(run({"draft": True, "mergeable": False}).status, Status.SKIP)

    def test_conflict_fails(self):
        r = run({"draft": False, "mergeable": False}, [PASS])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("conflicts", r.findings[0])

    def test_missing_qa_fails(self):
        r = run({"draft": False, "mergeable": True}, [OTHER])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("QA gate", r.findings[0])

    def test_latest_qa_verdict_wins_by_time_not_list_position(self):
        self.assertEqual(run({"draft": False, "mergeable": True}, [PASS, FAIL]).status, Status.PASS)  # PASS is newer
        self.assertEqual(run({"draft": False, "mergeable": True}, [FAIL, PASS]).status, Status.PASS)
        newer_fail = dict(FAIL, created_at="2026-01-01T00:00:09Z")
        self.assertEqual(run({"draft": False, "mergeable": True}, [newer_fail, PASS]).status, Status.FAIL)

    def test_qa_is_opt_in(self):
        ctx = FixtureContext({"pr": {"draft": False, "mergeable": True}, "comments": []})
        self.assertEqual(ReadyMeansReady().run(ctx).status, Status.PASS)

    def test_unknown_mergeable_is_not_a_conflict(self):
        self.assertEqual(run({"draft": False, "mergeable": None}, [PASS]).status, Status.PASS)

    def test_param_require_qa_false_and_custom_gate(self):
        self.assertEqual(run({"draft": False, "mergeable": True}, [], {"qa_gates": []}).status, Status.PASS)
        self.assertEqual(run({"draft": False, "mergeable": True}, [OTHER], {"qa_gates": ["build→validate"]}).status, Status.PASS)

    def test_no_pr_skips(self):
        self.assertEqual(run(None).status, Status.SKIP)


if __name__ == "__main__":
    unittest.main()
