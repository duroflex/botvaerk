import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_pr_closes import PrCloses
from botvaerk_checks.context.fixture import FixtureContext

from .helpers import pr


def run(head_ref, body="", prefix=None):
    d = pr(head_ref, body)
    if prefix:
        d["config"] = {"params": {"build.branch-name": {"prefix": prefix}}}
    return PrCloses().run(FixtureContext(d))


class PrClosesTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run("claude/feat-68-x", "Closes #68").status, Status.PASS)

    def test_prefix_param(self):
        self.assertEqual(run("bot/feat-68-x", "Closes #68", prefix="bot/").status, Status.PASS)
        self.assertEqual(run("bot/feat-68-x", "no link", prefix="bot/").status, Status.FAIL)
        self.assertEqual(run("bot/feat-68-x", "Closes #7", prefix="bot/").status, Status.FAIL)

    def test_type_with_digits(self):
        self.assertEqual(run("claude/e2e-68-x", "Closes #68").status, Status.PASS)
        self.assertEqual(run("claude/e2e-68-x", "no link").status, Status.FAIL)

    def test_pass_dependabot(self):
        self.assertEqual(run("dependabot/pip/x").status, Status.PASS)

    def test_fail_missing(self):
        r = run("claude/feat-68-x", "no link")
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("Closes #68", r.findings[0])

    def test_fail_other_issue(self):
        self.assertEqual(run("claude/feat-68-x", "Closes #68, fixes #7").status, Status.FAIL)

    def test_skip_no_issue(self):
        r = run("claude/docs-readme", "")
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])

    def test_fail_closes_but_branch_names_no_issue(self):
        r = run("claude/docs-tidy", "Closes #7")
        self.assertEqual(r.status, Status.FAIL)
        self.assertEqual(
            r.findings,
            ("PR closes #7 but the branch names no issue; rename the branch to claude/<type>-7-<topic>",),
        )

    def test_skip_no_pr(self):
        self.assertEqual(PrCloses().run(FixtureContext()).status, Status.SKIP)
