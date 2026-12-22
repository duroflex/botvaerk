import os
import tempfile
import unittest

from .helpers import cli3

GOOD = "### QA report\nQA by: qa | Sonnet\nOverall: PASS\nReviewed head: abcdef1\n| AC1 | PASS | ran the tests, 3 passed |\n"
ISSUE = "## Acceptance criteria\nAC1: it works\nBuilt by: build | Opus\n"


def write(d, name, text):
    p = os.path.join(d, name)
    with open(p, "w") as f:
        f.write(text)
    return p


class LintQaReportTest(unittest.TestCase):
    def test_pass_with_issue(self):
        with tempfile.TemporaryDirectory() as d:
            rc, out, _ = cli3("lint-qa-report", write(d, "c.md", GOOD), "--issue-file", write(d, "i.md", ISSUE))
        self.assertEqual((rc, out.strip()), (0, "QA report lint: no findings"))

    def test_pass_without_issue_skips_independence(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(cli3("lint-qa-report", write(d, "c.md", GOOD))[0], 0)

    def test_fail_findings(self):
        with tempfile.TemporaryDirectory() as d:
            rc, out, _ = cli3("lint-qa-report", write(d, "c.md", "### QA report\nOverall: <PASS|FAIL>\n"))
        self.assertEqual(rc, 1)
        self.assertIn("Overall", out)

    def test_missing_rows_are_reported_once(self):
        with tempfile.TemporaryDirectory() as d:
            rc, out, _ = cli3("lint-qa-report", write(d, "c.md", GOOD.replace("| AC1 | PASS | ran the tests, 3 passed |\n", "")))
        self.assertEqual(rc, 1)
        self.assertEqual(out.count("per-criterion"), 1, out)

    def test_placeholder_evidence_fails(self):
        for ph in ("<pasted output>", "[pasted output]", "(pasted output)", "{output}", "TBD",
                   "<pasted real output, metric, log>"):
            with tempfile.TemporaryDirectory() as d:
                rc, out, _ = cli3("lint-qa-report", write(d, "c.md", GOOD.replace("ran the tests, 3 passed", ph)))
            self.assertEqual(rc, 1, ph)
            self.assertIn("evidence", out)

    def test_real_evidence_containing_placeholder_words_or_brackets_passes(self):
        for ev in ("<3 passed>", "ran <cmd>: 3 passed", "output: 3 passed"):
            with tempfile.TemporaryDirectory() as d:
                rc, _, _ = cli3("lint-qa-report", write(d, "c.md", GOOD.replace("ran the tests, 3 passed", ev)))
            self.assertEqual(rc, 0, ev)

    def test_same_model_fails_with_issue(self):
        with tempfile.TemporaryDirectory() as d:
            rc, out, _ = cli3("lint-qa-report", write(d, "c.md", GOOD.replace("Sonnet", "Opus")), "--issue-file", write(d, "i.md", ISSUE))
        self.assertEqual(rc, 1)

    def test_canonical_template_passes_lint_and_merge_gate_rules(self):
        tpl = ("### QA report (#7)\nEnvironment and version: x\n| Acceptance criterion | Verdict (PASS / FAIL) | Evidence |\n"
               "|---|---|---|\n| AC1 | PASS | 3 passed |\nBugs filed: none\nRegression checks: ok\n"
               "Overall: PASS\nQA by: qa | Sonnet 5.5\nReviewed head: " + "a" * 40 + "\n")
        with tempfile.TemporaryDirectory() as d:
            rc, out, _ = cli3("lint-qa-report", write(d, "c.md", tpl), "--issue-file", write(d, "i.md", ISSUE),
                              "--pr-body-file", write(d, "b.md", "Built by: build | Opus 5.5\n"))
        self.assertEqual((rc, out.strip()), (0, "QA report lint: no findings"))

    def test_missing_or_invalid_reviewed_head_is_flagged(self):
        for bad in ("", "Reviewed head:\n", "Reviewed head: abc\n", "Reviewed head: zzzzzzzz\n"):
            with tempfile.TemporaryDirectory() as d:
                rc, out, _ = cli3("lint-qa-report", write(d, "c.md", GOOD.replace("Reviewed head: abcdef1\n", bad)))
            self.assertEqual(rc, 1, bad)
            self.assertIn("Reviewed head", out)
        with tempfile.TemporaryDirectory() as d:
            rc, out, _ = cli3("lint-qa-report", write(d, "c.md", GOOD.replace("Reviewed head: abcdef1", "**Reviewed head:** `ABCDEF1`")))
        self.assertEqual(rc, 0, out)

    def test_missing_qa_by_fails_without_duplicates(self):
        with tempfile.TemporaryDirectory() as d:
            rc, out, _ = cli3("lint-qa-report", write(d, "c.md", GOOD.replace("QA by: qa | Sonnet\n", "")))
        lines = out.strip().splitlines()
        self.assertEqual(rc, 1)
        self.assertEqual(len(lines), len(set(lines)))
        self.assertEqual(sum("QA by" in x for x in lines), 1)

    def test_pr_body_same_model_fails(self):
        with tempfile.TemporaryDirectory() as d:
            rc, out, _ = cli3("lint-qa-report", write(d, "c.md", GOOD), "--pr-body-file", write(d, "b.md", "Built by: b | Sonnet\n"))
        self.assertEqual(rc, 1)

    def test_missing_file(self):
        self.assertEqual(cli3("lint-qa-report", "/nonexistent/x.md")[0], 2)
