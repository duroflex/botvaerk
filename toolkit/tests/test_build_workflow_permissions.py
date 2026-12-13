import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_workflow_permissions import WorkflowPermissions
from botvaerk_checks.context.fixture import FixtureContext

CALLER = ".github/workflows/caller.yml"
CALLEE = ".github/workflows/callee.yml"
CALLEE_TEXT = """on: workflow_call
permissions: {}
jobs:
  a:
    permissions:
      contents: read
      issues: write
    runs-on: x
"""


def caller(perms):
    return f"on: push\njobs:\n  call:\n{perms}    uses: ./.github/workflows/callee.yml\n"


def run(text, config=None, files=None):
    f = {CALLER: text, CALLEE: CALLEE_TEXT, **(files or {})}
    return WorkflowPermissions().run(FixtureContext({"changed_files": [CALLER], "files": f, "config": config}))


class WorkflowPermissionsTest(unittest.TestCase):
    def test_pass_exact_and_higher(self):
        self.assertEqual(run(caller("    permissions:\n      contents: write\n      issues: write\n")).status, Status.PASS)

    def test_pass_write_all(self):
        self.assertEqual(run(caller("    permissions: write-all\n")).status, Status.PASS)

    def test_fail_missing_scope_and_level(self):
        r = run(caller("    permissions:\n      contents: read\n      issues: read\n"))
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("issues: write", r.findings[0])

    def test_fail_no_permissions(self):
        self.assertEqual(run(caller("")).status, Status.FAIL)

    def test_top_level_permissions_inherited(self):
        text = "permissions:\n  contents: read\n  issues: write\n" + caller("")
        self.assertEqual(run(text).status, Status.PASS)

    def test_remote_unknown_warns_known_checks(self):
        text = "jobs:\n  c:\n    permissions:\n      contents: read\n    uses: o/r/.github/workflows/w.yml@" + "a" * 40 + "\n"
        self.assertEqual(run(text).status, Status.WARN)
        cfg = {"params": {"build.workflow-permissions": {"callee_permissions": {"o/r/.github/workflows/w.yml": ["issues: write"]}}}}
        self.assertEqual(run(text, cfg).status, Status.FAIL)

    def test_skip_no_call(self):
        r = run("jobs:\n  a:\n    runs-on: x\n")
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])
