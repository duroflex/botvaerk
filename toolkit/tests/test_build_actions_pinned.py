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


class ActionsPinnedRegressionTest(unittest.TestCase):
    def test_unreadable_changed_workflow_fails(self):
        r = ActionsPinned().run(FixtureContext({"changed_files": [WF], "files": {}}))
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn(WF, r.findings[0])

    def test_composite_action_checked(self):
        p = ".github/actions/x/action.yml"
        ctx = FixtureContext({"changed_files": [p], "files": {p: "runs:\n  steps:\n    - uses: actions/checkout@v4\n"}})
        r = ActionsPinned().run(ctx)
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn(f"{p}:3", r.findings[0])

    def test_composite_action_yaml_ext(self):
        p = ".github/actions/x/action.yaml"
        ctx = FixtureContext({"changed_files": [p], "files": {p: f"- uses: actions/checkout@{SHA}\n"}})
        self.assertEqual(ActionsPinned().run(ctx).status, Status.PASS)

    def test_flow_style_uses(self):
        self.assertEqual(run("steps:\n  - {uses: actions/checkout@v4}\n").status, Status.FAIL)
        self.assertEqual(run("steps:\n  - {name: x, uses: actions/checkout@v4}\n").status, Status.FAIL)
        self.assertEqual(run(f"steps:\n  - {{uses: actions/checkout@{SHA}}}\n").status, Status.PASS)
