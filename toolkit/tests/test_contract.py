import socket
import unittest
from unittest import mock

from botvaerk_checks import runner
from botvaerk_checks.api import Result, Status
from botvaerk_checks.context.fixture import FixtureContext


def no_network(*a, **k):
    raise AssertionError("network access attempted")


class ContractTest(unittest.TestCase):
    def test_every_check_honours_contract(self):
        checks = runner.discover(project_dir=None)
        self.assertTrue(checks)
        with mock.patch.object(socket, "socket", no_network), \
                mock.patch.object(socket, "create_connection", no_network):
            for c in checks:
                with self.subTest(check=c.id):
                    self.assertRegex(c.id, r"^[a-z]+\.[a-z0-9-]+$")
                    r = c.run(FixtureContext())
                    self.assertIsInstance(r, Result)
                    self.assertEqual(r.check_id, c.id)
                    self.assertIn(r.status, (Status.PASS, Status.FAIL, Status.SKIP))
                    if r.status is Status.SKIP:
                        self.assertTrue(any(f.strip() for f in r.findings))
