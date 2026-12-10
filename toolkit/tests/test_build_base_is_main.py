import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_base_is_main import BaseIsMain
from botvaerk_checks.context.fixture import FixtureContext

from .helpers import pr


def run(base_ref, head_ref="claude/feat-1-x", config=None):
    data = pr(head_ref)
    data["pr"]["base_ref"] = base_ref
    if config:
        data["config"] = config
    return BaseIsMain().run(FixtureContext(data))


class BaseIsMainTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run("main").status, Status.PASS)

    def test_fail_stacked(self):
        r = run("claude/feat-2-parent")
        self.assertEqual(r.status, Status.FAIL)
        self.assertEqual(
            r.findings,
            ("base is 'claude/feat-2-parent', not 'main': do not stack PRs; wait for the parent PR "
             "to merge, then branch from fresh main and retarget",),
        )

    def test_param_override(self):
        cfg = {"params": {"build.base-is-main": {"default_branch": "trunk"}}}
        self.assertEqual(run("trunk", config=cfg).status, Status.PASS)
        r = run("main", config=cfg)
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("not 'trunk'", r.findings[0])

    def test_dependabot_not_exempt(self):
        self.assertEqual(run("claude/feat-2-parent", head_ref="dependabot/pip/x").status, Status.FAIL)

    def test_skip_no_pr(self):
        r = BaseIsMain().run(FixtureContext())
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])
