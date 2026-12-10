import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_actions_pinned import ActionsPinned
from botvaerk_checks.context.fixture import FixtureContext

SHA = "a" * 40
WF = ".github/workflows/ci.yml"


def run(text, changed=(WF,)):
    return ActionsPinned().run(FixtureContext({"changed_files": list(changed), "files": {WF: text}}))


class ActionsPinnedTest(unittest.TestCase):
    def test_pass(self):
        text = f"steps:\n  - uses: actions/checkout@{SHA} # v4\n  - uses: ./local\n  - uses: docker://alpine:3\n"
        self.assertEqual(run(text).status, Status.PASS)

    def test_fail_names_file_and_line(self):
        r = run(f"steps:\n  - uses: actions/checkout@{SHA}\n  - uses: actions/setup-python@v5\n")
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn(f"{WF}:3", r.findings[0])

    def test_fail_no_ref(self):
        self.assertEqual(run("  - uses: actions/checkout\n").status, Status.FAIL)

    def test_skip_no_workflow(self):
        r = run("x", changed=["README.md"])
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])
