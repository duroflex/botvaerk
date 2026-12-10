import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_pr_evidence import PrEvidence
from botvaerk_checks.context.fixture import FixtureContext

from .helpers import pr

EVIDENCE = "\n## How it was verified\n```\n12 passed\n```\n"


def run(ref, body):
    return PrEvidence().run(FixtureContext(pr(ref, body)))


class PrEvidenceTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run("claude/feat-42-x", "Closes #42" + EVIDENCE).status, Status.PASS)

    def test_pass_no_issue_branch(self):
        self.assertEqual(run("claude/chore-deps", "x" + EVIDENCE).status, Status.PASS)

    def test_pass_dependabot(self):
        self.assertEqual(run("dependabot/pip/x", "").status, Status.PASS)

    def test_closes_is_not_checked_here(self):
        self.assertEqual(run("claude/feat-42-x", "text" + EVIDENCE).status, Status.PASS)

    def test_fail_no_evidence(self):
        r = run("claude/feat-42-x", "Closes #42")
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("verified", r.findings[0])

    def test_fail_empty_section(self):
        body = "Closes #42\n## How it was verified\n```\n```\n## Other\nx"
        self.assertEqual(run("claude/feat-42-x", body).status, Status.FAIL)

    def test_skip_no_pr(self):
        r = PrEvidence().run(FixtureContext())
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])
