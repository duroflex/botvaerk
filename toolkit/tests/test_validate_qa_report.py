import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.validate_qa_report import ValidateQaReport
from botvaerk_checks.context.fixture import FixtureContext
from botvaerk_checks.lib import gates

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
QA = """### QA report (#7)
Environment and version: test
| Acceptance criterion | Verdict (PASS / FAIL) | Evidence |
|---|---|---|
| AC1 | PASS | ran suite, 3 passed |
| AC2 | PASS | e2e run output: ok |
Overall: PASS
QA by: thread-qa | model-b
"""


def run(qa=QA, issue=ISSUE, extra=(), pr_body=None):
    comments = list(extra) + ([{"body": qa, "user": "bot", "created_at": "2026-01-01", "url": "u"}] if qa else [])
    data = {"issue": {"number": 7, "body": issue}, "comments": comments}
    if pr_body is not None:
        data["pr"] = {"number": 9, "body": pr_body}
    return ValidateQaReport().run(FixtureContext(data))


class ValidateQaReportTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run().status, Status.PASS)

    def test_release_report_header_rule_matches_the_gates(self):
        from botvaerk_release.collect import QA_HEADER_RE
        for body in ("### qa report", "🔍 QA\n### QA report"):
            self.assertTrue(QA_HEADER_RE.search(body), body)
        self.assertFalse(QA_HEADER_RE.search("a\nb\n### QA report"))

    def test_role_tag_line_before_header_still_counts(self):
        from botvaerk_checks.lib.gates import is_qa_report
        self.assertTrue(is_qa_report("🔍 QA\n### QA report (#7)\nOverall: PASS"))
        self.assertFalse(is_qa_report("text\nmore\n### QA report"))

    def test_fail_no_report(self):
        r = run(None)
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("no '### QA report'", r.findings[0])

    def test_fail_overall_fail_or_missing_evidence(self):
        self.assertEqual(run(QA.replace("Overall: PASS", "Overall: FAIL")).status, Status.FAIL)
        self.assertEqual(run(QA.replace("ran suite, 3 passed", "")).status, Status.FAIL)
        self.assertEqual(run(QA.replace("| AC2 | PASS | e2e run output: ok |\n", "")).status, Status.FAIL)

    def test_placeholder_evidence_fails(self):
        for ph in ("<pasted output>", "[pasted output]", "(pasted output)", "{output}", "TBD",
                   "<pasted real output, metric, log>", " <...> "):
            r = run(QA.replace("ran suite, 3 passed", ph))
            self.assertEqual(r.status, Status.FAIL, ph)
            self.assertIn("no evidence for AC1", " ".join(r.findings))

    def test_real_evidence_containing_placeholder_words_or_brackets_passes(self):
        for ev in ("<3 passed>", "ran <cmd>: 3 passed", "output: 3 passed"):
            self.assertEqual(run(QA.replace("ran suite, 3 passed", ev)).status, Status.PASS, ev)

    def test_built_by_in_pr_body_only(self):
        issue = ISSUE.replace("Built by: thread-dev | model-a\n", "")
        self.assertEqual(run(issue=issue).status, Status.FAIL)
        self.assertEqual(run(issue=issue, pr_body="Built by: thread-dev | model-a").status, Status.PASS)

    def test_pr_body_same_thread_and_model_fail(self):
        issue = ISSUE.replace("Built by: thread-dev | model-a\n", "")
        self.assertEqual(run(issue=issue, pr_body="Built by: thread-qa | model-a").status, Status.FAIL)
        self.assertEqual(run(issue=issue, pr_body="Built by: thread-dev | model-b").status, Status.FAIL)

    def test_fail_same_thread(self):
        self.assertEqual(run(QA.replace("thread-qa", "Thread-Dev")).status, Status.FAIL)
        self.assertEqual(run(QA.replace("thread-qa", "Thread dev")).status, Status.FAIL)

    def test_fail_same_model(self):
        self.assertEqual(run(QA.replace("model-b", "MODEL-A")).status, Status.FAIL)

    def test_built_by_in_build_plan_comment(self):
        issue = ISSUE.replace("Built by: thread-dev | model-a\n", "")
        self.assertEqual(run(issue=issue).status, Status.FAIL)
        plan = {"body": "### Build plan (#7)\nBuilt by: thread-dev | model-a", "created_at": "2025"}
        self.assertEqual(run(issue=issue, extra=[plan]).status, Status.PASS)

    def test_overall_template_placeholder_fails(self):
        r = run(QA.replace("Overall: PASS", "Overall: PASS | FAIL"))
        self.assertEqual(r.status, Status.FAIL)
        self.assertTrue(any("PASS | FAIL" in e or "template" in e for e in r.findings))

    def test_overall_must_be_exactly_pass(self):
        for good in ("Overall: PASS", "overall: pass", "**Overall:** **PASS**", "- Overall: `PASS`"):
            self.assertEqual(run(QA.replace("Overall: PASS", good)).status, Status.PASS, good)
        for bad in ("Overall: PASS but flaky", "Overall: PASSED", "Overall: PASS | FAIL", "Overall:"):
            self.assertEqual(run(QA.replace("Overall: PASS", bad)).status, Status.FAIL, bad)

    def test_row_rules_shared_with_the_merge_gate(self):
        row = "| AC2 | PASS | e2e run output: ok |\n"
        for name, qa in (("duplicate", QA.replace(row, row + row)),
                         ("fail then pass", QA.replace(row, "| AC2 | FAIL | broke |\n" + row)),
                         ("outside", QA.replace(row, row + "| AC9 | FAIL | broke |\n")),
                         ("inexact", QA.replace(row, row.replace("PASS", "PASS (partly)")))):
            with self.subTest(name):
                self.assertEqual(run(qa).status, Status.FAIL)
        no_plan = ISSUE.replace("## Test plan\n- AC1: unit\n- AC2: e2e\n", "")
        self.assertEqual(run(issue=no_plan).status, Status.PASS)
        self.assertEqual(run(QA.replace(row, ""), issue=no_plan).status, Status.FAIL)

    def test_letter_suffix_id_needs_and_accepts_its_own_row(self):
        issue = ISSUE.replace("- AC1: it works\n", "- AC1: it works\n- AC1b: and again\n")
        self.assertIn("no PASS/FAIL verdict for AC1b", " ".join(run(issue=issue).findings))
        both = QA.replace("| AC1 | PASS | ran suite, 3 passed |", "| AC1 | PASS | ran suite, 3 passed |\n| AC1b | PASS | ran again, 3 passed |")
        self.assertEqual(run(qa=both, issue=issue).status, Status.PASS, run(qa=both, issue=issue).findings)

    def test_overall_concerns_is_not_a_pass(self):
        qa = QA.replace("Overall: PASS", "Overall: CONCERNS")
        r = run(qa)
        self.assertEqual(r.status, Status.FAIL)
        self.assertTrue(any("CONCERNS" in e and "does not pass" in e for e in r.findings))
        self.assertEqual(gates.qa_summary({"body": ISSUE}, [{"body": qa}])["verdict"], "CONCERNS")

    def test_model_names_normalised(self):
        issue = ISSUE.replace("model-a", "claude-sonnet-5-5")
        for alias in ("Sonnet 5.5", "sonnet-5-5", "SONNET 5.5", "claude-sonnet-5.5", "Claude Sonnet 5.5"):
            self.assertEqual(run(QA.replace("model-b", alias), issue=issue).status, Status.FAIL, alias)
        self.assertEqual(run(QA.replace("model-b", "claude-opus-5-5"), issue=issue).status, Status.PASS)

    def test_fail_pr_without_linked_issue(self):
        r = ValidateQaReport().run(FixtureContext({"pr": {"head_ref": "claude/docs-tidy", "body": "tidy"}}))
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("no linked issue", r.findings[0])

    def test_skip_no_issue(self):
        r = ValidateQaReport().run(FixtureContext())
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])


class MultiBuilderTest(unittest.TestCase):
    TWO = "Built by: thread-a | model-a\nBuilt by: thread-c | model-c\n"

    def qa(self, by):
        return QA.replace("QA by: thread-qa | model-b", f"QA by: {by}")

    def test_qa_equal_to_either_builder_model_fails(self):
        for by in ("thread-q | model-a", "thread-q | model-c"):
            with self.subTest(by=by):
                self.assertEqual(run(self.qa(by), pr_body=self.TWO).status, Status.FAIL)

    def test_qa_equal_to_either_builder_thread_fails(self):
        for by in ("thread-a | model-b", "thread-c | model-b"):
            with self.subTest(by=by):
                self.assertEqual(run(self.qa(by), pr_body=self.TWO).status, Status.FAIL)

    def test_qa_on_a_third_model_passes(self):
        self.assertEqual(run(self.qa("thread-q | model-b"), pr_body=self.TWO).status, Status.PASS)

    def test_builders_from_issue_and_pr_body_both_count(self):
        r = run(self.qa("thread-q | model-c"), pr_body="Built by: thread-c | model-c\n")
        self.assertEqual(r.status, Status.FAIL)

    def test_one_error_per_clashing_builder(self):
        r = run(self.qa("thread-a | model-c"), pr_body=self.TWO)
        self.assertEqual(len([e for e in r.findings if "build" in e]), 2)

    def test_placeholder_and_fenced_lines_are_skipped(self):
        body = "Built by: <thread> | <model>\n```\nBuilt by: x | model-b\n```\n"
        self.assertEqual(gates.parse_all_built_by({"body": ISSUE}, [], body), [("thread-dev", "model-a")])
