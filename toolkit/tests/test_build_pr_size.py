import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_pr_size import PrSize
from botvaerk_checks.context.fixture import FixtureContext


def run(pr, diff_stat=None, config=None):
    return PrSize().run(FixtureContext({"pr": pr, "diff_stat": diff_stat or {}, "config": config}))


class PrSizeTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run({"additions": 200, "deletions": 199}).status, Status.PASS)

    def test_fail(self):
        r = run({"additions": 300, "deletions": 100})
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("400", r.findings[0])

    def test_generated_ignored(self):
        stat = {"files": {"a.py": {"additions": 10, "deletions": 0}, "lock.json": {"additions": 900, "deletions": 0}}}
        cfg = {"params": {"build.pr-size": {"generated_globs": ["*.json"]}}}
        self.assertEqual(run({"additions": 910}, stat, cfg).status, Status.PASS)
        self.assertEqual(run({"additions": 910}, stat).status, Status.FAIL)

    def test_max_lines_param(self):
        cfg = {"params": {"build.pr-size": {"max_lines": 10}}}
        self.assertEqual(run({"additions": 10}, config=cfg).status, Status.FAIL)

    def test_skip_no_size_data(self):
        r = run({"title": "x"})
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])

    def test_skip_no_pr(self):
        r = PrSize().run(FixtureContext())
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])
