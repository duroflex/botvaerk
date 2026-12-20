import json
import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.any_labels_allowed import LabelsAllowed
from botvaerk_checks.context.fixture import FixtureContext
from botvaerk_checks.lib import labels as lib

LIST = json.dumps([
    {"name": "bug", "reader": "flow.py", "prefix": False},
    {"name": "gate:waived:", "reader": "waivers.py", "prefix": True},
])


def run(pr_labels=("bug",), issue_labels=None, text=LIST):
    d = {"pr": {"number": 1, "labels": list(pr_labels)}}
    if issue_labels is not None:
        d["issue"] = {"number": 9, "labels": list(issue_labels)}
    if text is not None:
        d["trusted_files"] = {".botvaerk/labels.json": text}
        d["files"] = {".botvaerk/labels.json": "[]"}  # a PR cannot widen its own list
    else:
        d["trusted_files"] = {}
    return LabelsAllowed().run(FixtureContext(d))


class LabelsAllowedTest(unittest.TestCase):
    def test_pass_exact_and_prefix(self):
        self.assertEqual(run(("bug", "gate:waived:build.x"), ["bug"]).status, Status.PASS)

    def test_fail_names_each_label_and_where(self):
        r = run(("bug", "wip"), ["nice-to-have"])
        self.assertEqual(r.status, Status.FAIL)
        self.assertEqual(len(r.findings), 2)
        self.assertIn("wip", r.findings[0])
        self.assertIn("the PR", r.findings[0])
        self.assertIn("issue #9", r.findings[1])
        self.assertIn("reader", r.findings[1])

    def test_exact_entry_is_not_a_prefix(self):
        self.assertEqual(run(("bugs",)).status, Status.FAIL)

    def test_skip_without_list(self):
        r = run(text=None)
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])

    def test_skip_no_pr(self):
        self.assertEqual(LabelsAllowed().run(FixtureContext({})).status, Status.SKIP)

    def test_missing_reader_is_a_config_error(self):
        r = run(text=json.dumps([{"name": "bug", "prefix": False}]))
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("no reader", r.findings[0])

    def test_parse_errors(self):
        self.assertTrue(lib.parse("{")[1])
        self.assertTrue(lib.parse("{}")[1])
        self.assertTrue(lib.parse('[{"name": "a", "reader": "x", "prefix": "yes"}]')[1])
        self.assertTrue(lib.parse('[{"reader": "x"}]')[1])
        self.assertEqual(lib.parse('[{"name": "a", "reader": "x"}]')[1], [])


if __name__ == "__main__":
    unittest.main()
