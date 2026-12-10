import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_branch_name import BranchName
from botvaerk_checks.context.fixture import FixtureContext

from .helpers import pr


def run(ref, params=None):
    d = pr(ref)
    if params is not None:
        d["config"] = {"params": {"build.branch-name": params}}
    return BranchName().run(FixtureContext(d))


class BranchNameTest(unittest.TestCase):
    def test_pass(self):
        for ref in ["dependabot/npm_and_yarn/x-1.2.3", "claude/feat-57-split-parser", "claude/fix-3-a",
                    "claude/chore-bump-deps", "claude/docs-12-readme", "claude/sec-tighten-perms"]:
            with self.subTest(ref=ref):
                self.assertEqual(run(ref).status, Status.PASS)

    def test_fail(self):
        for ref in ["claude/feat-split-parser", "claude/fix-typo", "claude/wip-1-x", "claude/feat-1-Bad_Topic",
                    "claude/feat-1-a--b", "claude/feat", "feature/x", "main"]:
            with self.subTest(ref=ref):
                r = run(ref)
                self.assertEqual(r.status, Status.FAIL)
                self.assertTrue(r.findings[0])

    def test_closes_is_not_checked_here(self):
        d = pr("claude/feat-57-x", "no link")
        self.assertEqual(BranchName().run(FixtureContext(d)).status, Status.PASS)

    def test_params_prefix_types_issue(self):
        p = {"prefix": "bot/", "types": "feat", "require_issue_types": ""}
        self.assertEqual(run("bot/feat-a", p).status, Status.PASS)
        self.assertEqual(run("bot/feat-a", {"prefix": "bot/", "types": ["feat"], "require_issue_types": ["feat"]}).status, Status.FAIL)
        self.assertEqual(run("bot/fix-1-a", {"prefix": "bot/", "types": "feat"}).status, Status.FAIL)

    def test_skip_no_pr(self):
        r = BranchName().run(FixtureContext())
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])
