import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_supply_chain_pin import SupplyChainPin
from botvaerk_checks.context.fixture import FixtureContext

GOOD = f"Revision: {'a' * 40}\nSHA-256: {'b' * 64}\nMirror: s3://mirror/model\nowner-yes: https://github.com/o/r/issues/1#issuecomment-2\n"


def run(body, src="m = AutoModel.from_pretrained('x')"):
    return SupplyChainPin().run(FixtureContext({"changed_files": ["m.py"], "files": {"m.py": src}, "pr": {"body": body}}))


class SupplyChainPinTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run(GOOD).status, Status.PASS)

    def test_fail_missing_all(self):
        r = run("nothing here")
        self.assertEqual(r.status, Status.FAIL)
        self.assertEqual(len(r.findings), 4)

    def test_fail_short_sha(self):
        r = run(GOOD.replace("b" * 64, "b" * 10))
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("SHA-256", r.findings[0])

    def test_skip_no_download(self):
        r = run("", src="print('hi')")
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])


class OwnerYesLinkTest(unittest.TestCase):
    def test_plain_url_is_not_a_comment_link(self):
        body = GOOD.replace("https://github.com/o/r/issues/1#issuecomment-2", "https://example.com")
        self.assertEqual(run(body).status, Status.FAIL)
