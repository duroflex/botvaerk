import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_built_by import BuiltBy
from botvaerk_checks.context.fixture import FixtureContext


def run(**d):
    return BuiltBy().run(FixtureContext(d))


class BuiltByTest(unittest.TestCase):
    def test_pass_pr_body(self):
        self.assertEqual(run(pr={"body": "Built by: thread-1 | Opus 4"}).status, Status.PASS)

    def test_pass_issue_body(self):
        self.assertEqual(run(pr={"body": ""}, issue={"body": "Built by: t | Sonnet"}).status, Status.PASS)

    def test_pass_build_plan_comment(self):
        c = [{"body": "### Build plan\nBuilt by: t | Sonnet"}]
        self.assertEqual(run(pr={"body": ""}, comments=c).status, Status.PASS)

    def test_fail_missing(self):
        r = run(pr={"body": "Built by: only-thread"})
        self.assertEqual(r.status, Status.FAIL)

    def test_skip_draft(self):
        r = run(pr={"body": "", "draft": True})
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])

    def test_fail_built_by_inside_fence(self):
        self.assertEqual(run(pr={"body": "```\nBuilt by: t | Sonnet\n```"}).status, Status.FAIL)
