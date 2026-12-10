import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_operator_steps import OperatorSteps
from botvaerk_checks.context.fixture import FixtureContext

PROFILE = "# Profile\n\n## Operator steps\n- `rag/rbac/*`\n- scripts/setup.sh\n\n## Other\n- x\n"


def run(files, body="", profile=PROFILE, config=None):
    return OperatorSteps().run(FixtureContext({"pr": {"head_ref": "x", "body": body}, "changed_files": files, "profile_text": profile, "config": config}))


class OperatorStepsTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run(["rag/rbac/role.yaml"], "Closes #1\n\n## Operator steps\n1. kubectl apply -f x\n").status, Status.PASS)

    def test_pass_custom_section(self):
        cfg = {"params": {"build.operator-steps": {"profile_section": "Other"}}}
        self.assertEqual(run(["x"], "## Operator steps\nnone needed", config=cfg).status, Status.PASS)

    def test_fail_missing(self):
        r = run(["scripts/setup.sh"], "body")
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("Operator steps", r.findings[0])

    def test_fail_empty(self):
        self.assertEqual(run(["scripts/setup.sh"], "## Operator steps\n\n## Next\nx").status, Status.FAIL)

    def test_skip_no_match(self):
        self.assertEqual(run(["README.md"]).status, Status.SKIP)

    def test_skip_no_globs(self):
        r = run(["scripts/setup.sh"], profile="")
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])
