import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_no_shared_append import NoSharedAppend
from botvaerk_checks.context.fixture import FixtureContext


def run(changed, labels=(), params=None):
    d = {"changed_files": changed, "pr": {"labels": list(labels)}}
    if params:
        d["config"] = {"params": {"build.no-shared-append": params}}
    return NoSharedAppend().run(FixtureContext(d))


class NoSharedAppendTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run(["src/a.py"]).status, Status.PASS)

    def test_pass_with_label(self):
        self.assertEqual(run(["CHANGELOG.md"], ["changelog-edit"]).status, Status.PASS)

    def test_pass_with_dict_label(self):
        self.assertEqual(run(["CHANGELOG.md"], [{"name": "changelog-edit"}]).status, Status.PASS)

    def test_fail(self):
        r = run(["CHANGELOG.md"])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("CHANGELOG.md", r.findings[0])

    def test_fail_custom_param(self):
        self.assertEqual(run(["docs/log.md"], params={"shared_files": ["docs/log.md"]}).status, Status.FAIL)
