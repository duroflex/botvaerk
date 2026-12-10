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
