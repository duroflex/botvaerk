import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_ready_means_ready import ReadyMeansReady
from botvaerk_checks.context.fixture import FixtureContext

PASS = {"body": "### Gate: Validate → Deliver  (#1)\nVerdict: PASS\nChecked by: qa  (author was: developer)\n"}
FAIL = {"body": "### Gate: Validate → Deliver  (#1)\nVerdict: FAIL\nChecked by: qa  (author was: developer)\n"}
OTHER = {"body": "### Gate: Build → Validate  (#1)\nVerdict: PASS\nChecked by: qa  (author was: developer)\n"}


def run(pr, comments=(), params=None):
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

    def test_latest_qa_verdict_wins(self):
        self.assertEqual(run({"draft": False, "mergeable": True}, [PASS, FAIL]).status, Status.FAIL)
        self.assertEqual(run({"draft": False, "mergeable": True}, [FAIL, PASS]).status, Status.PASS)

    def test_unknown_mergeable_is_not_a_conflict(self):
        self.assertEqual(run({"draft": False, "mergeable": None}, [PASS]).status, Status.PASS)

    def test_param_require_qa_false_and_custom_gate(self):
        self.assertEqual(run({"draft": False, "mergeable": True}, [], {"require_qa": False}).status, Status.PASS)
        self.assertEqual(run({"draft": False, "mergeable": True}, [OTHER], {"qa_gates": ["build→validate"]}).status, Status.PASS)

    def test_no_pr_skips(self):
        self.assertEqual(run(None).status, Status.SKIP)


if __name__ == "__main__":
    unittest.main()
