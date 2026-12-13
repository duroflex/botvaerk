import os
import tempfile
import unittest

from .helpers import cli3

GOOD = "### QA report\nQA by: qa | Sonnet\nOverall: PASS\n| AC1 | PASS | ran the tests, 3 passed |\n"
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

    def test_missing_file(self):
        self.assertEqual(cli3("lint-qa-report", "/nonexistent/x.md")[0], 2)
