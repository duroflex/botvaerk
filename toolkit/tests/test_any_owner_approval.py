import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.any_owner_approval import OwnerApproval
from botvaerk_checks.context.fixture import FixtureContext

LINK = "https://x/1#issuecomment-1"
GATE = {"user": "bot", "url": "https://x/1#issuecomment-2",
        "body": f"### Gate: Ready → Build  (#5)\nVerdict: PASS\nChecked by: QA  (author was: Spec)\nOwner yes: {LINK}"}


def run(yes, owner="dad", gate=GATE):
    comments = [gate] + ([{"user": yes[0], "body": yes[1], "url": LINK}] if yes else [])
    return OwnerApproval().run(FixtureContext({"comments": comments, "config": {"owner": owner}}))


class OwnerApprovalTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run(("dad", "Yes, go ahead")).status, Status.PASS)

    def test_pass_custom_words(self):
        ctx = FixtureContext({"comments": [GATE, {"user": "dad", "body": "ja, tak", "url": LINK}],
                              "config": {"owner": "dad", "params": {"any.owner-approval": {"approve_words": ["ja"]}}}})
        self.assertEqual(OwnerApproval().run(ctx).status, Status.PASS)

    def test_fail_other_user(self):
        r = run(("mallory", "yes"))
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("not the owner", r.findings[0])

    def test_fail_not_approval(self):
        self.assertEqual(run(("dad", "wait, not yet")).status, Status.FAIL)

    def test_fail_link_missing(self):
        self.assertEqual(run(None).status, Status.FAIL)

    def test_skip_no_owner_gate(self):
        g = dict(GATE, body="### Gate: Build → Validate  (#5)\nVerdict: PASS\nChecked by: QA")
        r = run(("dad", "yes"), gate=g)
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])

    def test_skip_no_owner(self):
        self.assertEqual(run(("dad", "yes"), owner="").status, Status.SKIP)

    def test_fail_loose_first_word(self):
        for body in ("Go away, not releasing this", "OK, but not yet", "yes but hold on", "Yes - don't ship", "ikke ok"):
            self.assertEqual(run(("dad", body)).status, Status.FAIL, body)

    def test_pass_strict_forms(self):
        for body in ("Yes", "Go.", "ok - ship it", "Yes\nbut later notes"):
            self.assertEqual(run(("dad", body)).status, Status.PASS, body)

    def test_fail_later_owner_hold(self):
        later = {"user": "dad", "body": "Wait, stop the release", "url": "https://x/1#issuecomment-9"}
        comments = [GATE, {"user": "dad", "body": "yes", "url": LINK}, later]
        ctx = FixtureContext({"comments": comments, "config": {"owner": "dad"}})
        self.assertEqual(OwnerApproval().run(ctx).status, Status.FAIL)

    def test_fail_fragment_only_match(self):
        gate = dict(GATE, body=GATE["body"].replace(LINK, "https://x/OTHER/9#issuecomment-1"))
        self.assertEqual(run(("dad", "yes"), gate=gate).status, Status.FAIL)
