"""Parity: the engine checks agree with the original scripts/stage_gates.py on pass/fail for test-plan, qa-report and ci.

The old script is read from git (ref OLD_REF) into a temp dir and run with --fixture; the test skips when the ref is absent.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_ci_green import CiGreen
from botvaerk_checks.checks.ready_test_plan import ReadyTestPlan
from botvaerk_checks.checks.validate_qa_report import ValidateQaReport
from botvaerk_checks.context.fixture import FixtureContext

OLD_REF = "origin/claude/feat-61-qa-gates-test-report"
REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")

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
PR_BODY = "Closes #7\n\n## How it was verified\n```\nRan 3 tests\nOK\n```\n"
QA = """### QA report (#7)
| Acceptance criterion | Verdict | Evidence |
|---|---|---|
| AC1 | PASS | ran suite, 3 passed |
| AC2 | PASS | e2e run output: ok |
Overall: PASS
QA by: thread-qa | model-b
"""


def done(id_, name, conclusion, t, wf=None, status="completed"):
    r = {"id": id_, "name": name, "status": status, "conclusion": conclusion, "started_at": t}
    if wf is not None:
        r["workflow"] = wf
    return r


def case(name, issue=ISSUE, body=PR_BODY, qa=QA, runs=(), head_ref="claude/feat-7-x"):
    return {"name": name, "issue": issue, "body": body, "qa": qa, "runs": list(runs), "head_ref": head_ref}


CASES = [
    case("all green"),
    case("no test plan", issue=ISSUE.split("## Test plan")[0] + "Built by: thread-dev | model-a\n"),
    case("plan without level", issue=ISSUE.replace("AC2: e2e", "AC2: later")),
    case("ac missing from plan", issue=ISSUE.replace("- AC2: e2e\n", "")),
    case("no linked issue", body="no link here\n", head_ref="claude/docs-tidy"),
    case("no qa report", qa=None),
    case("qa overall fail", qa=QA.replace("Overall: PASS", "Overall: FAIL")),
    case("qa same thread", qa=QA.replace("thread-qa", "Thread-Dev")),
    case("qa thread name contains build thread", qa=QA.replace("thread-qa", "thread-dev-2")),
    case("qa two overall lines", qa=QA.replace("Overall: PASS\n", "Overall: FAIL\nOverall: PASS\n")),
    case("qa concerns", qa=QA.replace("Overall: PASS", "Overall: CONCERNS")),
    case("ci failed, other workflow, same name", runs=[done(1, "check", "failure", "2026-01-01T10:00:00Z", wf=1),
                                                       done(2, "check", "success", "2026-01-01T11:00:00Z", wf=2)]),
    case("ci rerun in same workflow supersedes", runs=[done(1, "check", "failure", "2026-01-01T10:00:00Z", wf=1),
                                                       done(2, "check", "success", "2026-01-01T11:00:00Z", wf=1)]),
    case("ci rerun, success then failure", runs=[done(1, "check", "success", "2026-01-01T10:00:00Z", wf=1),
                                                 done(2, "check", "failure", "2026-01-01T11:00:00Z", wf=1)]),
    case("ci pending", runs=[done(1, "unit", None, "2026-01-01T10:00:00Z", status="in_progress")]),
    case("ci own stage-gates ignored", runs=[done(1, "stage-gates", "failure", "2026-01-01T10:00:00Z")]),
    case("ci similar name not ignored", runs=[done(1, "my stage-gates helper", "failure", "2026-01-01T10:00:00Z")]),
]


def old_fixture(c):
    comments = [{"body": c["qa"], "user": {"login": "bot"}, "created_at": "2026-01-01"}] if c["qa"] else []
    return {"repo_owner": "dad", "pr": {"number": 8, "title": "t", "body": c["body"], "labels": [], "head": {"sha": "abc"}},
            "issue": {"number": 7, "body": c["issue"], "labels": []}, "comments": comments,
            "pr_comments": [], "events": [], "check_runs": c["runs"]}


def new_context(c):
    linked = re.search(r"\bcloses\s+#7\b", c["body"], re.I) or re.match(r"^claude/[a-z]+-7-", c["head_ref"])
    comments = [{"body": c["qa"], "user": "bot", "created_at": "2026-01-01"}] if c["qa"] else []
    return FixtureContext({"pr": {"head_ref": c["head_ref"], "body": c["body"]},
                           "issue": {"number": 7, "body": c["issue"]} if linked else None,
                           "comments": comments, "check_runs": c["runs"]})


class ParityStageGatesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.dir = cls._tmp.name
        for f in ("stage_gates.py", "check_pr_body.py"):
            p = subprocess.run(["git", "show", f"{OLD_REF}:scripts/{f}"], cwd=REPO, capture_output=True, text=True)
            if p.returncode != 0:
                cls._tmp.cleanup()
                raise unittest.SkipTest(f"git ref {OLD_REF} not available (scripts/{f}): {p.stderr.strip()}")
            with open(os.path.join(cls.dir, f), "w", encoding="utf-8") as fh:
                fh.write(p.stdout)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def old_status(self, c):
        fx = os.path.join(self.dir, "fixture.json")
        with open(fx, "w", encoding="utf-8") as f:
            json.dump(old_fixture(c), f)
        p = subprocess.run([sys.executable, os.path.join(self.dir, "stage_gates.py"), "--fixture", fx],
                           capture_output=True, text=True)
        self.assertIn(p.returncode, (0, 1), p.stderr)
        return dict((g, s) for s, g in re.findall(r"^\[(\w+)\] (\S+)", p.stdout, re.M))

    def test_table(self):
        self.assertGreaterEqual(len(CASES), 8)
        for c in CASES:
            with self.subTest(c["name"]):
                old = self.old_status(c)
                ctx = new_context(c)
                for gate, check in (("test-plan", ReadyTestPlan()), ("qa-report", ValidateQaReport()), ("ci", CiGreen())):
                    new = check.run(ctx).status
                    self.assertNotEqual(new, Status.SKIP, f"{gate} must not skip")
                    self.assertEqual(new == Status.PASS, old[gate] == "PASS", f"{gate}: old {old[gate]}, new {new.value}")

    def test_required_cases_fail(self):
        by = {c["name"]: c for c in CASES}
        self.assertEqual(self.old_status(by["ci failed, other workflow, same name"])["ci"], "FAIL")
        self.assertEqual(self.old_status(by["no linked issue"])["qa-report"], "FAIL")


if __name__ == "__main__":
    unittest.main()
