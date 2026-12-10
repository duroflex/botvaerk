import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.operate_incident import Incident
from botvaerk_checks.context.fixture import FixtureContext

FULL = """### Incident report (#9)  Severity: SEV2
Impact: 40 users, 2h
Timeline: 10:00 alert, 10:30 rollback
Root cause: bad migration
Regression test: tests/test_migration.py
Follow-ups: #21 #22 (label source:operate)
"""


def run(body, labels=("incident",)):
    issue = {"number": 9, "body": body, "labels": [{"name": l} for l in labels]}
    return Incident().run(FixtureContext({"issue": issue}))


class IncidentTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run(FULL).status, Status.PASS)

    def test_fail_missing_fields(self):
        r = run(FULL.replace("Impact: 40 users, 2h\n", "").replace("Regression test: tests/test_migration.py\n", "Regression test: later\n"))
        self.assertEqual(r.status, Status.FAIL)
        self.assertEqual(len(r.findings), 2)

    def test_fail_followups_unlabelled(self):
        r = run(FULL.replace("(label source:operate)", ""))
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("source:operate", r.findings[0])

    def test_skip_not_incident(self):
        r = run("", labels=("bug",))
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])


class IncidentRegressionLinkTest(unittest.TestCase):
    def test_fail_na_and_pass_links(self):
        self.assertEqual(run(FULL.replace("tests/test_migration.py", "n/a")).status, Status.FAIL)
        for v in ("#30", "https://github.com/o/r/pull/3", "tests/test_x.py"):
            self.assertEqual(run(FULL.replace("tests/test_migration.py", v)).status, Status.PASS, v)
