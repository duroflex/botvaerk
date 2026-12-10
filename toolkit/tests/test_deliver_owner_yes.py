import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.deliver_owner_yes import DeliverOwnerYes
from botvaerk_checks.context.fixture import FixtureContext


def run(comments, owner="dad"):
    return DeliverOwnerYes().run(FixtureContext({"comments": comments, "config": {"owner": owner}}))


class DeliverOwnerYesTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run([{"user": "dad", "body": "Godkendt, ship it"}]).status, Status.PASS)

    def test_fail_other_user(self):
        self.assertEqual(run([{"user": "bot", "body": "yes"}]).status, Status.FAIL)

    def test_fail_no_comments(self):
        r = run([])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("owner", r.findings[0])

    def test_skip_no_owner(self):
        r = run([{"user": "dad", "body": "yes"}], owner="")
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])

    def test_fail_loose_first_word(self):
        for body in ("Go away, not releasing this", "OK, but not yet", "yes, wait", "Go away"):
            self.assertEqual(run([{"user": "dad", "body": body}]).status, Status.FAIL, body)

    def test_pass_strict_forms(self):
        for body in ("Yes", "Go.", "ok - ship it"):
            self.assertEqual(run([{"user": "dad", "body": body}]).status, Status.PASS, body)

    def test_fail_later_hold_revokes(self):
        r = run([{"user": "dad", "body": "yes"}, {"user": "dad", "body": "hold on, wait"}])
        self.assertEqual(r.status, Status.FAIL)

    def test_later_hold_by_other_user_ignored(self):
        r = run([{"user": "dad", "body": "yes"}, {"user": "bot", "body": "wait"}])
        self.assertEqual(r.status, Status.PASS)
