import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_pr_attribution import PrAttribution
from botvaerk_checks.context.fixture import FixtureContext

L1 = '<!-- claude-projects-attribution: {"github_login":"x"} -->'
L2 = "_Requested by **Dad**_"


def run(body, config=None):
    return PrAttribution().run(FixtureContext({"pr": {"body": body}, "config": config}))


class PrAttributionTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run(f"{L1}\n\n{L2}\nCloses #1").status, Status.PASS)

    def test_pass_custom_patterns(self):
        cfg = {"params": {"build.pr-attribution": {"patterns": ["^hello", "^world"]}}}
        self.assertEqual(run("hello\nworld", cfg).status, Status.PASS)

    def test_fail_missing_line2(self):
        r = run(L1 + "\nCloses #1")
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("line 2", r.findings[0])

    def test_fail_empty(self):
        self.assertEqual(len(run("").findings), 2)

    def test_fail_empty_patterns(self):
        cfg = {"params": {"build.pr-attribution": {"patterns": []}}}
        r = run("anything", cfg)
        self.assertEqual(r.status, Status.FAIL)
        self.assertTrue(r.findings[0])

    def test_skip_no_pr(self):
        r = PrAttribution().run(FixtureContext())
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])
