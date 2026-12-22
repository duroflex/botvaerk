import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_pin_on_main import PinOnMain
from botvaerk_checks.context.fixture import FixtureContext

SHA = "a" * 40
WF = ".github/workflows/x.yml"
USE = f"jobs:\n  a:\n    uses: o/botvaerk/.github/workflows/reusable-toolkit-pr.yml@{SHA}\n"


def run(text=USE, reach=None, config=None, changed=(WF,)):
    return PinOnMain().run(FixtureContext({"changed_files": list(changed), "files": {WF: text}, "repo": "o/r",
                                           "reachable": reach or {}, "config": config}))


class PinOnMainTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run(reach={f"o/botvaerk@{SHA}": True}).status, Status.PASS)

    def test_fail_not_on_main(self):
        r = run(reach={f"o/botvaerk@{SHA}": False})
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn(f"{WF}:3", r.findings[0])

    def test_warn_unknown(self):
        self.assertEqual(run().status, Status.WARN)

    def test_out_of_scope_ignored(self):
        text = f"    uses: other/x/.github/workflows/y.yml@{SHA}\n    uses: o/r/.github/workflows/y.yml@{SHA}\n    uses: o/botvaerk/w.yml@v1\n"
        self.assertEqual(run(text).status, Status.PASS)

    def test_params_repos(self):
        cfg = {"params": {"build.pin-on-main": {"repos": ["other/x"]}}}
        text = f"    uses: other/x/.github/workflows/y.yml@{SHA}\n"
        self.assertEqual(run(text, {f"other/x@{SHA}": False}, cfg).status, Status.FAIL)

    def test_skip_no_workflow(self):
        r = run(changed=["README.md"])
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])


class GitHubReachableTest(unittest.TestCase):
    def test_status_mapping(self):
        from botvaerk_checks.context.github import GitHubContext
        for status, want in (("behind", True), ("identical", True), ("ahead", False), ("diverged", False)):
            ctx = GitHubContext("o/r", 1, gh=lambda p, s=status: {"status": s})
            self.assertIs(ctx.reachable_from("o/x", "main", SHA), want)
