import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_changelog_fragment import ChangelogFragment
from botvaerk_checks.context.fixture import FixtureContext

from .helpers import pr


def run(ref, changed=(), labels=(), files=None, params=None):
    d = pr(ref, changed_files=list(changed), labels=list(labels), files=files or {})
    if params:
        d["config"] = {"params": {"build.changelog-fragment": params}}
    return ChangelogFragment().run(FixtureContext(d))


class ChangelogFragmentTest(unittest.TestCase):
    def test_pass_clean(self):
        r = run("claude/feat-49-x", ["changelog.d/49-x.md"], files={"changelog.d/49-x.md": "- a\n"})
        self.assertEqual(r.status, Status.PASS)

    def test_pass_legacy_and_readme(self):
        r = run("claude/chore-t", ["changelog.d/legacy-1-a.md", "changelog.d/README.md"],
                files={"changelog.d/legacy-1-a.md": "- a\n", "changelog.d/README.md": ""})
        self.assertEqual(r.status, Status.PASS)

    def test_fail_bad_name(self):
        r = run("claude/chore-t", ["changelog.d/Foo.md"], files={"changelog.d/Foo.md": "- a\n"})
        self.assertEqual(r.status, Status.FAIL)

    def test_fail_empty(self):
        r = run("claude/feat-49-x", ["changelog.d/49-x.md"], files={"changelog.d/49-x.md": "  \n"})
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("empty", r.findings[0])

    def test_fail_needs_fragment(self):
        self.assertEqual(run("claude/feat-49-x", ["scripts/a.py"]).status, Status.FAIL)
        self.assertEqual(run("claude/feat-49-x", ["changelog.d/4-x.md"], files={"changelog.d/4-x.md": "x"}).status, Status.FAIL)

    def test_fail_changelog_edit(self):
        r = run("claude/chore-t", ["CHANGELOG.md"])
        self.assertEqual(r.status, Status.FAIL)

    def test_changelog_edit_allowed(self):
        self.assertEqual(run("claude/chore-t", ["CHANGELOG.md"], ["changelog-edit"]).status, Status.PASS)
        self.assertEqual(run("claude/chore-release-1-0-0", ["CHANGELOG.md"]).status, Status.PASS)
        self.assertEqual(run("claude/chore-3-release-v1", ["CHANGELOG.md"]).status, Status.PASS)

    def test_exemptions(self):
        self.assertEqual(run("claude/docs-49-x", ["docs/a.md"]).status, Status.PASS)
        self.assertEqual(run("claude/feat-49-x", ["docs/a.md"], ["no-changelog"]).status, Status.PASS)
        self.assertEqual(run("claude/chore-tidy", ["a"]).status, Status.PASS)
        self.assertEqual(run("dependabot/pip/x", ["a"]).status, Status.PASS)

    def test_param_dir(self):
        r = run("claude/feat-49-x", ["notes/49-x.md"], files={"notes/49-x.md": "x"}, params={"fragments_dir": "notes"})
        self.assertEqual(r.status, Status.PASS)

    def test_skip_disabled(self):
        r = run("claude/feat-49-x", ["a"], params={"enabled": False})
        self.assertEqual(r.status, Status.SKIP)
        self.assertEqual(r.findings, (
            "changelog fragments are not used in this repo (params.enabled=false in .botvaerk/config.json)",))
        self.assertEqual(run("claude/feat-49-x", ["a"], params={"enabled": True}).status, Status.FAIL)

    def test_skip_no_pr(self):
        r = ChangelogFragment().run(FixtureContext())
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])
