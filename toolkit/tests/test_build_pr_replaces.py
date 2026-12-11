import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_pr_replaces import PrReplaces
from botvaerk_checks.context.fixture import FixtureContext

from .helpers import pr


def run(ref, body):
    return PrReplaces().run(FixtureContext(pr(ref, body)))


class PrReplacesTest(unittest.TestCase):
    def test_pass_same_line(self):
        self.assertEqual(run("claude/feat-42-x", "Removes: the old script").status, Status.PASS)

    def test_pass_heading_section(self):
        self.assertEqual(run("claude/feat-42-x", "## Replaces\nscripts/old.py, now a check\n").status, Status.PASS)

    def test_pass_nothing_because(self):
        self.assertEqual(run("claude/feat-42-x", "**Removes / replaces:** nothing, because it is new\n").status, Status.PASS)

    def test_pass_dependabot(self):
        self.assertEqual(run("dependabot/pip/x", "").status, Status.PASS)

    def test_fail_missing(self):
        r = run("claude/feat-42-x", "Closes #42\n## Verified\nok")
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("Removes", r.findings[0])

    def test_fail_empty_same_line(self):
        self.assertEqual(run("claude/feat-42-x", "Removes / replaces:\n").status, Status.FAIL)

    def test_fail_empty_section(self):
        body = "## Removes\n```\n```\n## Other\nx"
        self.assertEqual(run("claude/feat-42-x", body).status, Status.FAIL)

    def test_fail_placeholder(self):
        for body in ("Removes / replaces: <what this removes>", "## Replaces\n<list here>\n", "Removes: <x> later"):
            self.assertEqual(run("claude/feat-42-x", body).status, Status.FAIL, body)

    def test_fail_todo_na(self):
        for body in ("Removes: TODO", "Removes / replaces: n/a", "Replaces: N/A", "Removes: TBD"):
            self.assertEqual(run("claude/feat-42-x", body).status, Status.FAIL, body)

    def test_nothing_needs_because(self):
        self.assertEqual(run("claude/feat-42-x", "Removes: Nothing").status, Status.FAIL)
        self.assertEqual(run("claude/feat-42-x", "Removes: nothing, because").status, Status.FAIL)
        self.assertEqual(run("claude/feat-42-x", "Removes: Nothing, because it is a new file").status, Status.PASS)

    def test_fail_prose_with_replaces(self):
        self.assertEqual(run("claude/feat-42-x", "The new check replaces the old script and removes dead code.").status, Status.FAIL)
        self.assertEqual(run("claude/feat-42-x", "Replaces the old script.").status, Status.FAIL)

    def test_fail_fenced_label(self):
        self.assertEqual(run("claude/feat-42-x", "```\nRemoves: x\n```\n").status, Status.FAIL)
        self.assertEqual(run("claude/feat-42-x", "~~~\nRemoves: x\n~~~\n").status, Status.FAIL)

    def test_fail_html_comment_template(self):
        self.assertEqual(run("claude/feat-42-x", "<!--\nRemoves / replaces: what this removes\n-->\n").status, Status.FAIL)
        self.assertEqual(run("claude/feat-42-x", "<!-- Removes: x -->").status, Status.FAIL)

    def test_fail_heading_with_fenced_body(self):
        self.assertEqual(run("claude/feat-42-x", "## Removes\n```\nold.py\n```\n").status, Status.FAIL)

    def test_pass_past_tense_and_bold_heading(self):
        self.assertEqual(run("claude/feat-42-x", "Removed: old.py").status, Status.PASS)
        self.assertEqual(run("claude/feat-42-x", "**Replaced:** old.py with new.py").status, Status.PASS)
        self.assertEqual(run("claude/feat-42-x", "### **Removes**\nold.py\n").status, Status.PASS)
        self.assertEqual(run("claude/feat-42-x", "- Removes / replaces: old.py").status, Status.PASS)

    def test_fail_word_prefix(self):
        self.assertEqual(run("claude/feat-42-x", "removeschedule: x").status, Status.FAIL)
        self.assertEqual(run("claude/feat-42-x", "Removed-by: x\n").status, Status.FAIL)

    def test_skip_no_pr(self):
        r = PrReplaces().run(FixtureContext())
        self.assertEqual(r.status, Status.SKIP)
