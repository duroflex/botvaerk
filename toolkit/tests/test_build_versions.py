import json
import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_versions import Versions
from botvaerk_checks.context.fixture import FixtureContext

P = "plugins/botvaerk/.claude-plugin/plugin.json"


def run(version, changelog, params=None, plugin_text=None):
    files = {P: plugin_text if plugin_text is not None else json.dumps({"version": version})}
    if changelog is not None:
        files["CHANGELOG.md"] = changelog
    d = {"files": files}
    if params:
        d["config"] = {"params": {"build.versions": params}}
    return Versions().run(FixtureContext(d))


class VersionsTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run("0.2.0", "# Changelog\n\n## Unreleased\n- x\n\n## 0.2.0\n- y\n").status, Status.PASS)

    def test_pass_v_prefix(self):
        self.assertEqual(run("0.2.0", "## v0.2.0\n").status, Status.PASS)

    def test_fail_mismatch(self):
        r = run("0.1.0", "# Changelog\n\n## 0.2.0\n")
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("0.2.0", r.findings[0])

    def test_fail_no_heading(self):
        self.assertEqual(run("0.1.0", "# Changelog\n").status, Status.FAIL)

    def test_fail_no_changelog_or_bad_json(self):
        self.assertEqual(run("0.1.0", None).status, Status.FAIL)
        self.assertEqual(run(None, "## 0.1.0\n", plugin_text="{oops").status, Status.FAIL)

    def test_params(self):
        d = {"files": {"p.json": '{"version":"1.0.0"}', "C.md": "## 1.0.0\n"},
             "config": {"params": {"build.versions": {"plugin_json": "p.json", "changelog": "C.md"}}}}
        self.assertEqual(Versions().run(FixtureContext(d)).status, Status.PASS)

    def test_skip_no_plugin_file(self):
        r = Versions().run(FixtureContext())
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])
