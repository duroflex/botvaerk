import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_pr_title import PrTitle
from botvaerk_checks.context.fixture import FixtureContext


def run(title, head_ref="claude/feat-71-x", config=None, user=None):
    pr = {"title": title, "head_ref": head_ref}
    if user:
        pr["user"] = user
    return PrTitle().run(FixtureContext({"pr": pr, "config": config}))


class PrTitleTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run("feat: add checks").status, Status.PASS)

    def test_pass_dependabot(self):
        self.assertEqual(run("Bump x", "dependabot/pip/x", user="dependabot[bot]").status, Status.PASS)

    def test_fail_dependabot_branch_human_author(self):
        self.assertEqual(run("Bump x", "dependabot/pip/x", user="alice").status, Status.FAIL)
        self.assertEqual(run("Bump x", "dependabot/pip/x").status, Status.FAIL)

    def test_fail_bot_author_other_branch(self):
        self.assertEqual(run("Bump x", "claude/feat-1-x", user="dependabot[bot]").status, Status.FAIL)

    def test_fail_no_prefix(self):
        self.assertEqual(run("add checks").status, Status.FAIL)

    def test_fail_unknown_type(self):
        self.assertEqual(run("wip: add checks", "claude/wip-1-x").status, Status.FAIL)

    def test_fail_branch_mismatch(self):
        r = run("fix: add checks")
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("branch type 'feat'", r.findings[0])

    def test_params_allowed_types(self):
        cfg = {"params": {"build.pr-title": {"allowed_types": ["wip"]}}}
        self.assertEqual(run("wip: x", "claude/wip-1-x", cfg).status, Status.PASS)

    def test_skip_no_pr(self):
        r = PrTitle().run(FixtureContext())
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])
