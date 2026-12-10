import json
import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_a11y import A11y
from botvaerk_checks.context.fixture import FixtureContext


def run(changed, report=None):
    files = {} if report is None else {"a11y-report.json": report if isinstance(report, str) else json.dumps(report)}
    return A11y().run(FixtureContext({"changed_files": changed, "files": files}))


class A11yTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run(["web/a.tsx"], {"violations": [{"impact": "minor"}]}).status, Status.PASS)

    def test_fail_serious(self):
        self.assertEqual(run(["a.html"], {"violations": [{"impact": "critical"}]}).status, Status.FAIL)

    def test_fail_missing_report(self):
        r = run(["a.css"])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("a11y-report.json", r.findings[0])

    def test_fail_bad_json(self):
        self.assertEqual(run(["a.vue"], "not json").status, Status.FAIL)

    def test_skip_no_ui(self):
        r = run(["src/a.py"])
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])


class ImpactCaseTest(unittest.TestCase):
    def test_fail_mixed_case_impact(self):
        self.assertEqual(run(["a.html"], {"violations": [{"impact": "Critical"}]}).status, Status.FAIL)
        self.assertEqual(run(["a.html"], {"violations": [{"impact": "SERIOUS"}]}).status, Status.FAIL)
