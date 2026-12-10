import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.any_issue_metadata import IssueMetadata
from botvaerk_checks.context.fixture import FixtureContext

GOOD = {"number": 1, "type": "Feature", "labels": ["area:ai", "stage:ready"], "assignees": ["dad"]}


def run(issue=None, config=None):
    d = {} if issue is None else {"issue": {**GOOD, **issue}}
    if config:
        d["config"] = config
    return IssueMetadata().run(FixtureContext(d))


class IssueMetadataTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run({}).status, Status.PASS)

    def test_fail_one_finding_per_problem(self):
        r = run({"type": None, "labels": ["area:a", "area:b"], "assignees": []})
        self.assertEqual(r.status, Status.FAIL)
        self.assertEqual(len(r.findings), 4)

    def test_fail_type_from_params(self):
        r = run({"type": "Task"}, {"params": {"any.issue-metadata": {"types": ["Bug"]}}})
        self.assertEqual(r.status, Status.FAIL)

    def test_skip_no_issue(self):
        r = run()
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])
