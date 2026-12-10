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
        c = [{"body": "Built by: a\nADR: https://github.com/o/r/blob/main/docs/adr/0007-x.md"}]
        self.assertEqual(run(["chart/Chart.yaml"], "", c).status, Status.PASS)

    def test_fail_readme_and_prose(self):
        for body in ("see docs/adr/README.md", "No ADR needed", "ADR 7"):
            self.assertEqual(run(["go.mod"], body).status, Status.FAIL, body)

    def test_new_default_globs(self):
        for f in ("pyproject.toml", "uv.lock", "svc/yarn.lock", "Dockerfile", "Dockerfile.dev"):
            self.assertEqual(run([f], "no link").status, Status.FAIL, f)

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
