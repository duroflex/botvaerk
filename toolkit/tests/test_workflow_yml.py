import re
import unittest
from pathlib import Path

WF = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "toolkit-pr.yml"


class ToolkitPrWorkflow(unittest.TestCase):
    def setUp(self):
        self.text = WF.read_text(encoding="utf-8")
        self.lines = self.text.splitlines()

    def test_workflow_call_only_trigger(self):
        self.assertIn("workflow_call:", self.text)
        for other in ("pull_request:", "push:", "schedule:", "workflow_dispatch:"):
            self.assertNotIn("\n  " + other, self.text)

    def test_toolkit_ref_required(self):
        m = re.search(r"^      toolkit_ref:\n((?:        .*\n)+)", self.text, re.M)
        self.assertIsNotNone(m)
        self.assertRegex(m.group(1), r"required:\s*true")

    def test_no_expression_in_run_lines(self):
        in_run = False
        indent = 0
        for line in self.lines:
            stripped = line.lstrip()
            cur = len(line) - len(stripped)
            if in_run and stripped and cur <= indent:
                in_run = False
            if in_run:
                self.assertNotIn("${{", line)
            m = re.match(r"^(\s*)(- )?run:\s*(.*)$", line)
            if m:
                self.assertNotIn("${{", line)
                indent = len(m.group(1)) + (2 if m.group(2) else 0)
                in_run = m.group(3).strip() in ("|", ">", "|-", ">-")

    def test_uses_pinned_to_sha(self):
        uses = [l for l in self.lines if re.match(r"^\s*(- )?uses:", l)]
        self.assertTrue(uses)
        for l in uses:
            self.assertRegex(l, r"uses:\s*\S+@[0-9a-f]{40}(\s|$)")


if __name__ == "__main__":
    unittest.main()
