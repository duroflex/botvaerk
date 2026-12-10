import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.deliver_ops_handover import OpsHandover
from botvaerk_checks.context.fixture import FixtureContext

FULL = """### Ops hand-over
What to watch: error rate, logs
SLO: 99.5%, budget 3h
Runbook: docs/runbook.md
Records updated: data map
"""


def run(body=None):
    pr = None if body is None else {"head_ref": "x", "body": body}
    return OpsHandover().run(FixtureContext({"pr": pr}))


class OpsHandoverTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run(FULL).status, Status.PASS)

    def test_fail_missing_runbook(self):
        r = run(FULL.replace("Runbook: docs/runbook.md\n", "Runbook:\n"))
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("runbook", r.findings[0])

    def test_fail_empty_section(self):
        self.assertEqual(run("### Ops hand-over\n\n## Next\nx").status, Status.FAIL)

    def test_fail_missing_with_pr(self):
        self.assertEqual(run("nothing").status, Status.FAIL)

    def test_skip_empty_context(self):
        r = OpsHandover().run(FixtureContext({}))
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])
