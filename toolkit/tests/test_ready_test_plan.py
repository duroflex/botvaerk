import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.ready_test_plan import ReadyTestPlan
from botvaerk_checks.context.fixture import FixtureContext

ISSUE = """## Story
x
## Acceptance criteria
- AC1: it works
- AC2: it fails safely
## Test plan
- AC1: unit
- AC2: e2e
Built by: thread-dev | model-a
"""


def run(body=ISSUE, comments=()):
    return ReadyTestPlan().run(FixtureContext({"issue": {"number": 7, "body": body}, "comments": list(comments)}))


class ReadyTestPlanTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run().status, Status.PASS)

    def test_letter_suffix_ids_are_criteria_of_their_own(self):
        body = "## Acceptance criteria\n- AC1: a\n- AC1b: b\n## Test plan\n- AC1: unit\n"
        self.assertIn("AC1b", " ".join(run(body).findings))
        self.assertEqual(run(body + "- AC1b: e2e\n").status, Status.PASS)
        one = "## Acceptance criteria\n- AC1: a\n- AC1b: b\n\nTest plan: AC1 unit, AC1b e2e\n"
        self.assertEqual(run(one).status, Status.PASS)

    def test_prose_after_an_id_is_not_a_new_id(self):
        body = "## Acceptance criteria\n- AC1: a\n\nTest plan: AC1 b) unit\n"
        self.assertEqual(run(body).status, Status.PASS)

    def test_fail_no_test_plan(self):
        r = run(ISSUE.split("## Test plan")[0])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("no 'Test plan' section", r.findings[0])

    def test_fail_plan_without_level(self):
        self.assertEqual(run(ISSUE.replace("AC2: e2e", "AC2: later")).status, Status.FAIL)

    def test_fail_ac_missing_from_plan(self):
        r = run(ISSUE.replace("- AC2: e2e\n", ""))
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("AC2", r.findings[0])

    def test_pass_plan_in_comment(self):
        c = [{"body": "## Test plan\n- AC1: unit\n- AC2: integration", "user": "x", "created_at": "1"}]
        self.assertEqual(run(ISSUE.split("## Test plan")[0], c).status, Status.PASS)

    def test_one_line_form(self):
        head = ISSUE.split("## Test plan")[0]
        issue = head + "Test plan: AC1 unit (parse a fixture), AC2: e2e against synthetic data\n"
        self.assertEqual(run(issue).status, Status.PASS)
        self.assertEqual(run(issue.replace("AC2: e2e against synthetic data", "AC2: soon")).status, Status.FAIL)
        self.assertEqual(run(issue.replace(", AC2: e2e against synthetic data", "")).status, Status.FAIL)
        placeholder = head + "Test plan: <per acceptance criterion: level (unit, integration, e2e)>\n"
        self.assertEqual(run(placeholder).status, Status.FAIL)

    def test_skip_no_issue(self):
        r = ReadyTestPlan().run(FixtureContext())
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])

    def test_fail_pr_without_linked_issue(self):
        r = ReadyTestPlan().run(FixtureContext({"pr": {"head_ref": "claude/docs-tidy", "body": "tidy"}}))
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("no linked issue", r.findings[0])
