import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_adr_required import AdrRequired
from botvaerk_checks.context.fixture import FixtureContext


def run(files, body="", comments=(), config=None):
    return AdrRequired().run(FixtureContext({"pr": {"head_ref": "x", "body": body}, "changed_files": files, "comments": list(comments), "config": config}))


class AdrRequiredTest(unittest.TestCase):
    def test_pass_body_link(self):
        self.assertEqual(run(["rag/requirements-dev.txt"], "See docs/adr/0007-x.md").status, Status.PASS)

    def test_pass_plan_comment(self):
        c = [{"body": "Built by: a\nADR 7 accepted"}]
        self.assertEqual(run(["chart/Chart.yaml"], "", c).status, Status.PASS)

    def test_fail(self):
        r = run(["package-lock.json"], "no link")
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("ADR", r.findings[0])

    def test_fail_custom_glob(self):
        cfg = {"params": {"build.adr-required": {"dependency_globs": ["deps/*.toml"]}}}
        self.assertEqual(run(["deps/a.toml"], "", config=cfg).status, Status.FAIL)

    def test_skip(self):
        r = run(["README.md"])
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])
