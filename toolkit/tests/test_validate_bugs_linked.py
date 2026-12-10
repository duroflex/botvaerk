import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.validate_bugs_linked import BugsLinked
from botvaerk_checks.context.fixture import FixtureContext


def run(body=None):
    comments = [] if body is None else [{"user": "bot", "body": body, "created_at": "2026-12-01T10:00:00Z", "url": "u"}]
    return BugsLinked().run(FixtureContext({"comments": comments}))


class BugsLinkedTest(unittest.TestCase):
    def test_pass_refs(self):
        self.assertEqual(run("### QA report (#7)\nBugs found: #12, #13\nOverall: PASS").status, Status.PASS)

    def test_pass_none(self):
        self.assertEqual(run("### QA report (#7)\nBugs found: none\n").status, Status.PASS)

    def test_pass_bullets(self):
        self.assertEqual(run("### QA report (#7)\nBugs found:\n- #12\n- #13\n\nOverall: PASS").status, Status.PASS)

    def test_fail_missing_heading(self):
        r = run("### QA report (#7)\nOverall: PASS")
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("Bugs found", r.findings[0])

    def test_fail_bad_entry(self):
        r = run("### QA report (#7)\nBugs found: #12, login broken")
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("login", r.findings[0])

    def test_skip_no_report(self):
        r = run("just a comment")
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])


class BugsNoneTest(unittest.TestCase):
    def test_fail_none_with_refs(self):
        r = run("### QA report (#7)\nBugs found: none\n- #12\n")
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("none", r.findings[0])

    def test_pass_none_plain(self):
        self.assertEqual(run("### QA report (#7)\nBugs found: none\nOverall: PASS #7").status, Status.PASS)
