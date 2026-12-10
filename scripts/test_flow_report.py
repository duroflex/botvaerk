"""Tests for flow_report.py. Run: python3 -m unittest discover -s scripts"""
import datetime
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import flow_report as fr  # noqa: E402

OWNERS = {"dad"}


def issue(n, labels=(), state="open", reason=None, type_="Task", assignees=("dad",), body=""):
    return {"number": n, "state": state, "state_reason": reason, "type": {"name": type_} if type_ else None,
            "labels": [{"name": l} for l in labels], "assignees": [{"login": a} for a in assignees],
            "body": body, "created_at": "2026-12-03T00:00:00Z"}


def c(body, login="x"):
    return {"id": 1, "body": body, "user": {"login": login}}


def skipped(rows, role, what):
    r = next(r for r in rows if r["role"] == role and r["what"] == what)
    return r["skipped"], r["of"]


class Analyse(unittest.TestCase):
    def test_per_role_skips(self):
        good = issue(1, ["stage:validate", "area:x"], body="## Problem & Premise Brief\n## Spec\nAcceptance criteria\n## Test plan")
        bad = issue(2, ["stage:build"], type_=None, assignees=(), body="just an idea")
        cs = {1: [c("self-check: done"), c("QA by: thread B\nQA report", "qa"),
                  c("### Gate: Build → Validate  (#1)\nVerdict: PASS\n", "qa")]}
        rows = fr.analyse([good, bad], cs, OWNERS)
        self.assertEqual(skipped(rows, "Discovery", "Problem & Premise Brief"), ([2], 2))
        self.assertEqual(skipped(rows, "Spec", "spec"), ([2], 2))
        self.assertEqual(skipped(rows, "Test plan", "test plan"), ([2], 2))
        self.assertEqual(skipped(rows, "Gate owner", "Ready gate comment"), ([2], 2))
        self.assertEqual(skipped(rows, "Reviewer", "self-check stamp"), ([], 1))
        self.assertEqual(skipped(rows, "QA", "QA report (QA by:)"), ([], 1))
        self.assertEqual(skipped(rows, "Metadata", "GitHub Type"), ([2], 2))
        self.assertEqual(skipped(rows, "Metadata", "assignee"), ([2], 2))
        self.assertEqual(skipped(rows, "Metadata", "area: label"), ([2], 2))

    def test_new_issues_not_counted_for_later_roles(self):
        rows = fr.analyse([issue(1, ["stage:new", "area:x"])], {}, OWNERS)
        self.assertEqual(skipped(rows, "Spec", "spec"), ([], 0))
        self.assertEqual(skipped(rows, "QA", "QA report (QA by:)"), ([], 0))

    def test_stub_and_waiver_rules(self):
        i = issue(1, ["stage:validate", "area:x"])
        stub = c(fr.STUB_MARK + "\n### Gate: Build → Validate\nVerdict: PENDING (stub)\n", "bot")
        rows = fr.analyse([i], {1: [stub]}, OWNERS)
        self.assertEqual(skipped(rows, "QA", "Validate gate verdict"), ([1], 1))
        waived = c("### Gate: X → Y\nVerdict: WAIVED\n", "qa")
        self.assertEqual(skipped(fr.analyse([i], {1: [waived]}, OWNERS), "QA", "Validate gate verdict"), ([1], 1))
        waived["user"]["login"] = "dad"
        self.assertEqual(skipped(fr.analyse([i], {1: [waived]}, OWNERS), "QA", "Validate gate verdict"), ([], 1))

    def test_closed_below_min_stage(self):
        i = issue(1, ["stage:build", "area:x"], state="closed", reason="completed")
        what = "closed below minimum stage without PASS/WAIVED gate"
        self.assertEqual(skipped(fr.analyse([i], {}, OWNERS), "Flow manager", what), ([1], 1))
        self.assertEqual(skipped(fr.analyse([i], {1: [c("### Gate: A → B\nVerdict: PASS\n")]}, OWNERS), "Flow manager", what), ([], 1))
        self.assertEqual(skipped(fr.analyse([i], {}, OWNERS, "build"), "Flow manager", what), ([], 1))


class Render(unittest.TestCase):
    def test_report_has_marker_week_and_rows(self):
        issues = [issue(n, ["stage:build"], type_=None) for n in range(1, 15)]
        rows = fr.analyse(issues, {}, OWNERS)
        text = fr.render(rows, issues, datetime.date(2026, 12, 10))
        self.assertIn("botvaerk:flow-report week=2026-W50", text)
        self.assertIn("| Metadata | GitHub Type | 14 | 14 |", text)
        self.assertIn("+4 more", text)
        self.assertIn("Biggest gap", text)

    def test_no_gaps_message(self):
        rows = fr.analyse([], {}, OWNERS)
        self.assertIn("No gaps found", fr.render(rows, [], datetime.date(2026, 12, 10)))


class FakeApi:
    def __init__(self, existing_issue=None, comments=()):
        self.issue, self.comments, self.writes = existing_issue, list(comments), []

    def paginate(self, path):
        if path.startswith("issues?state=open&labels=flow-report"):
            return [self.issue] if self.issue else []
        return list(self.comments)

    def post(self, path, data=None):
        self.writes.append(("POST", path, data))
        if path == "issues":
            self.issue = {"number": 9, "body": data["body"], "node_id": "N"}
            return self.issue
        return None

    def patch(self, path, data=None):
        self.writes.append(("PATCH", path, data))

    def graphql(self, q, v=None):
        self.writes.append(("GRAPHQL", q.split("{")[0], v))


class Post(unittest.TestCase):
    def test_creates_issue_pins_and_comments(self):
        api = FakeApi()
        n = fr.post(api, "body", "2026-W50")
        self.assertEqual(n, 9)
        kinds = [w[0] for w in api.writes]
        self.assertIn("GRAPHQL", kinds)
        self.assertEqual(api.writes[-1], ("POST", "issues/9/comments", {"body": "body"}))

    def test_same_week_edits_not_duplicates(self):
        existing = {"number": 9, "body": fr.ISSUE_MARK, "node_id": "N"}
        api = FakeApi(existing, [{"id": 5, "body": "<!-- botvaerk:flow-report week=2026-W50 -->\nold"}])
        fr.post(api, "new", "2026-W50")
        self.assertEqual(api.writes, [("PATCH", "issues/comments/5", {"body": "new"})])

    def test_new_week_adds_comment(self):
        existing = {"number": 9, "body": fr.ISSUE_MARK}
        api = FakeApi(existing, [{"id": 5, "body": "<!-- botvaerk:flow-report week=2026-W49 -->\nold"}])
        fr.post(api, "new", "2026-W50")
        self.assertEqual(api.writes, [("POST", "issues/9/comments", {"body": "new"})])

    def test_pin_failure_is_not_fatal(self):
        api = FakeApi()
        api.graphql = lambda q, v=None: (_ for _ in ()).throw(RuntimeError("limit"))
        self.assertEqual(fr.post(api, "b", "2026-W50"), 9)


if __name__ == "__main__":
    unittest.main()
