import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_pr_replaces import PrReplaces
from botvaerk_checks.context.fixture import FixtureContext

from .helpers import pr


def run(ref, body):
    return PrReplaces().run(FixtureContext(pr(ref, body)))


class PrReplacesTest(unittest.TestCase):
    def test_pass_same_line(self):
        self.assertEqual(run("claude/feat-42-x", "Removes: the old script").status, Status.PASS)

    def test_pass_heading_section(self):
        self.assertEqual(run("claude/feat-42-x", "## Replaces\nscripts/old.py, now a check\n").status, Status.PASS)

    def test_pass_nothing_because(self):
        self.assertEqual(run("claude/feat-42-x", "**Removes / replaces:** nothing, because it is new\n").status, Status.PASS)

    def test_pass_dependabot(self):
        self.assertEqual(run("dependabot/pip/x", "").status, Status.PASS)

    def test_fail_missing(self):
        r = run("claude/feat-42-x", "Closes #42\n## Verified\nok")
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("Removes", r.findings[0])

    def test_fail_empty_same_line(self):
        self.assertEqual(run("claude/feat-42-x", "Removes / replaces:\n").status, Status.FAIL)

    def test_fail_empty_section(self):
        body = "## Removes\n```\n```\n## Other\nx"
        self.assertEqual(run("claude/feat-42-x", body).status, Status.FAIL)

    def test_skip_no_pr(self):
        r = PrReplaces().run(FixtureContext())
        self.assertEqual(r.status, Status.SKIP)
