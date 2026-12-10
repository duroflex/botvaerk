import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.any_gate_comment import GateComment
from botvaerk_checks.context.fixture import FixtureContext

YES = {"user": "dad", "body": "yes", "url": "https://x/1#issuecomment-1"}


def gate(frm="Build", to="Validate", verdict="PASS", checked="Checked by: QA  (author was: Builder)", extra=""):
    body = f"### Gate: {frm} → {to}  (#5)\nVerdict: {verdict}\n{checked}\n{extra}"
    return {"user": "bot", "body": body, "url": "https://x/1#issuecomment-2"}


def run(*comments):
    return GateComment().run(FixtureContext({"comments": list(comments), "config": {"owner": "dad"}}))


class GateCommentTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run(gate()).status, Status.PASS)

    def test_pass_owner_gate_with_link(self):
        r = run(YES, gate("New", "Ready", extra="Owner yes: https://x/1#issuecomment-1"))
        self.assertEqual(r.status, Status.PASS)

    def test_fail_no_verdict(self):
        c = gate()
        c["body"] = c["body"].replace("Verdict: PASS\n", "")
        self.assertEqual(run(c).status, Status.FAIL)

    def test_fail_same_checker(self):
        r = run(gate(checked="Checked by: Builder  (author was: Builder)"))
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("different hat", r.findings[0])

    def test_fail_owner_gate_without_link(self):
        r = run(gate("Ready", "Build"))
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("owner's yes", r.findings[0])

    def test_skip_no_gate(self):
        r = run(YES)
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])

    def test_fail_empty_checked_by(self):
        self.assertEqual(run(gate(checked="Checked by:\nNotes: x")).status, Status.FAIL)
        self.assertEqual(run(gate(checked="Checked by:  (author was: Builder)")).status, Status.FAIL)

    def test_fail_missing_author_was(self):
        r = run(gate(checked="Checked by: QA"))
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("author was", r.findings[0])

    def test_fail_same_hat_normalised(self):
        for checked in ("Checked by: builder hat  (author was: Builder)", "Checked by: BUILDER  (author was:  Builder Hat )"):
            self.assertEqual(run(gate(checked=checked)).status, Status.FAIL, checked)

    def test_fail_owner_link_not_comment(self):
        r = run(YES, gate("New", "Ready", extra="Owner yes: https://example.com/"))
        self.assertEqual(r.status, Status.FAIL)
