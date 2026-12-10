import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_toolkit_change_reason import ToolkitChangeReason
from botvaerk_checks.context.fixture import FixtureContext


def run(files, body=""):
    return ToolkitChangeReason().run(FixtureContext({"pr": {"head_ref": "x", "body": body}, "changed_files": files}))


class ToolkitChangeReasonTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run(["toolkit/a.py"], "Why the toolkit must change: steps get missed").status, Status.PASS)

    def test_fail_missing(self):
        r = run(["toolkit/a.py"], "nothing")
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("Why the toolkit must change", r.findings[0])

    def test_fail_empty(self):
        self.assertEqual(run(["toolkit/a.py"], "Why the toolkit must change:\nlater").status, Status.FAIL)

    def test_skip(self):
        r = run(["docs/a.md"])
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])
