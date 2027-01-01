import json
import os
import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.any_labels_allowed import LabelsAllowed
from botvaerk_checks.context.fixture import FixtureContext
from botvaerk_checks.lib import labels as lib

LIST = json.dumps([
    {"name": "bug", "reader": "flow.py", "prefix": False},
    {"name": "gate:waived:", "reader": "waivers.py", "prefix": True},
])


def run(pr_labels=("bug",), issue_labels=None, text=LIST, head=None):
    d = {"pr": {"number": 1, "labels": list(pr_labels)}}
    if issue_labels is not None:
        d["issue"] = {"number": 9, "labels": list(issue_labels)}
    if text is not None:
        d["trusted_files"] = {".botvaerk/labels.json": text}
        d["files"] = {".botvaerk/labels.json": "[]"}  # a PR cannot widen its own list
    else:
        d["trusted_files"] = {}
    if head is not None:
        d["changed_files"] = [lib.PATH]
        d["files"] = {lib.PATH: head}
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

    def test_pr_copy_is_validated_when_the_pr_changes_it(self):
        for broken in ("{", '[{"name": "bug", "prefix": false}]'):
            with self.subTest(broken=broken):
                r = run(head=broken)
                self.assertEqual(r.status, Status.FAIL)
                self.assertIn("this PR's copy", r.findings[0])

    def test_pr_copy_reports_errors_only_and_cannot_widen_the_list(self):
        self.assertEqual(run(head="[]").status, Status.PASS)  # valid: labels are still judged by the base
        r = run(("wip",), head=json.dumps([{"name": "wip", "reader": "x"}]))
        self.assertEqual(r.status, Status.FAIL)
        self.assertEqual(len(r.findings), 1)

    def test_pr_copy_errors_come_with_label_findings(self):
        r = run(("wip",), head="{")
        self.assertEqual(len(r.findings), 2)

    def test_pr_that_adds_a_broken_list_fails(self):
        self.assertEqual(run(text=None, head="{").status, Status.FAIL)

    def test_pr_that_deletes_the_list_passes(self):
        d = {"pr": {"number": 1, "labels": ["bug"]}, "changed_files": [lib.PATH], "files": {}, "trusted_files": {lib.PATH: LIST}}
        self.assertEqual(LabelsAllowed().run(FixtureContext(d)).status, Status.PASS)

    def test_repo_list_is_valid_has_bot_labels_and_no_area(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "..", lib.PATH), encoding="utf-8") as f:
            entries, errors = lib.parse(f.read())
        self.assertEqual(errors, [])
        root = os.path.join(os.path.dirname(__file__), "..", "..")
        readers = {e["name"]: e["reader"] for e in entries}
        for label in ("merge:reverted", "merge:unblock", "merge-red", "cleanup"):
            with open(os.path.join(root, readers[label]), encoding="utf-8") as f:
                self.assertIn(f'"{label}"', f.read())
        self.assertEqual([n for n in readers if n.startswith("area:")], [])

    def test_parse_errors(self):
        self.assertTrue(lib.parse("{")[1])
        self.assertTrue(lib.parse("{}")[1])
        self.assertTrue(lib.parse('[{"name": "a", "reader": "x", "prefix": "yes"}]')[1])
        self.assertTrue(lib.parse('[{"reader": "x"}]')[1])
        self.assertEqual(lib.parse('[{"name": "a", "reader": "x"}]')[1], [])


if __name__ == "__main__":
    unittest.main()
