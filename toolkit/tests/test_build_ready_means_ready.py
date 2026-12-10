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

    def test_trivial_self_check_counts_only_for_a_measured_trivial_diff(self):
        mark = {"created_at": "2026-01-01T00:00:03Z", "body": "QA: self-check (trivial)"}
        tiny = {"draft": False, "mergeable": True, "additions": 6, "deletions": 3}
        def go(pr, files):
            cfg = {"params": {"build.ready-means-ready": {"qa_gates": ["validate→deliver"]}}}
            return ReadyMeansReady().run(FixtureContext({"pr": pr, "comments": [mark], "changed_files": files, "config": cfg}))
        self.assertEqual(go(tiny, ["README.md"]).status, Status.PASS)
        self.assertEqual(go(dict(tiny, additions=11, deletions=0), ["README.md"]).status, Status.FAIL)  # 11 lines
        self.assertEqual(go(tiny, ["a.md", "b.md"]).status, Status.FAIL)  # 2 files
        self.assertEqual(go(tiny, ["toolkit/x.py"]).status, Status.FAIL)  # protected path
        self.assertEqual(go(tiny, []).status, Status.FAIL)
        self.assertEqual(go({"draft": False, "mergeable": True}, ["README.md"]).status, Status.FAIL)  # size unknown

    def test_trivial_mark_rules(self):
        tiny = {"draft": False, "mergeable": True, "additions": 2, "deletions": 0}
        def go(comments, files=("README.md",), pr=tiny):
            cfg = {"params": {"build.ready-means-ready": {"qa_gates": ["validate→deliver"]}}}
            return ReadyMeansReady().run(FixtureContext({"pr": pr, "comments": comments, "changed_files": list(files), "config": cfg}))
        mark = {"created_at": "2026-01-01T00:00:03Z", "body": "QA: self-check (trivial)"}
        self.assertEqual(go([mark]).status, Status.PASS)
        self.assertEqual(go([dict(FAIL), mark]).status, Status.FAIL)  # a FAIL verdict is never overridden
        self.assertEqual(go([dict(mark, body="not eligible for QA: self-check (trivial)")]).status, Status.FAIL)  # own line only
        self.assertEqual(go([dict(mark, body="Looks fine.\nQA: self-check (trivial)\n")]).status, Status.PASS)
        verdictless = {"created_at": "2026-01-01T00:00:02Z", "body": "### Gate: Validate → Deliver  (#1)\nChecked by: qa"}
        self.assertEqual(go([FAIL, verdictless, mark]).status, Status.FAIL)  # a verdict-less gate comment does not reset FAIL
        self.assertEqual(go([mark], files=("docs/ci.yml", ".github/workflows/ci.yml")).status, Status.FAIL)  # rename = 2 paths
        self.assertEqual(go([mark], pr=dict(tiny, additions=0)).status, Status.FAIL)  # binary or empty: 0 lines

    def test_trivial_mark_without_measuring_does_not_count_for_a_real_change(self):
        big = {"draft": False, "mergeable": True, "additions": 300, "deletions": 0}
        mark = {"created_at": "2026-01-01T00:00:03Z", "body": "QA: self-check (trivial)"}
        self.assertEqual(run(big, [mark]).status, Status.FAIL)

    def test_no_pr_skips(self):
        self.assertEqual(run(None).status, Status.SKIP)


if __name__ == "__main__":
    unittest.main()
