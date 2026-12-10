import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.ready_tenant import Tenant
from botvaerk_checks.context.fixture import FixtureContext


def run(body="", labels=("area:multi-tenant",), config=None):
    d = {"issue": {"number": 8, "body": body, "labels": list(labels)}}
    if config:
        d["config"] = config
    return Tenant().run(FixtureContext(d))


class TenantTest(unittest.TestCase):
    def test_pass_line(self):
        self.assertEqual(run("Tenant isolation: row-level security per tenant id").status, Status.PASS)

    def test_pass_heading(self):
        self.assertEqual(run("## Tenant isolation\n\nSeparate schema per tenant.\n").status, Status.PASS)

    def test_fail_missing(self):
        self.assertEqual(run("nothing").status, Status.FAIL)

    def test_fail_empty_answer(self):
        r = run("## Tenant isolation\n\n## Next\ntext")
        self.assertEqual(r.status, Status.FAIL)
        self.assertTrue(r.findings[0])

    def test_skip_other_label(self):
        r = run(labels=["area:ai"])
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])

    def test_params_label(self):
        cfg = {"params": {"ready.tenant": {"tenant_label": "mt"}}}
        self.assertEqual(run(labels=["mt"], config=cfg).status, Status.FAIL)

    def test_fail_placeholders(self):
        for body in ["Tenant isolation: TBD", "Tenant isolation: TODO", "## Tenant isolation\n\nTBD\n",
                     "Tenant isolation: <!-- say how -->", "## Tenant isolation\n<!-- explain -->\n\n## Next\nx",
                     "Tenant isolation: n/a"]:
            with self.subTest(body=body):
                self.assertEqual(run(body).status, Status.FAIL)
