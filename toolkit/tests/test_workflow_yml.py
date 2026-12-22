import re
import unittest
from pathlib import Path

WF = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "reusable-toolkit-pr.yml"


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

    def test_no_pull_request_target(self):
        self.assertNotIn("pull_request_target", self.text)

    def test_base_and_head_checkouts(self):
        for sha, path in (("base", "trusted"), ("head", "head")):
            self.assertRegex(
                self.text,
                r"ref: \$\{\{ github\.event\.pull_request\.%s\.sha \}\}\n\s+path: %s\n\s+persist-credentials: false" % (sha, path),
            )
        self.assertRegex(self.text, r"path: toolkit-src\n\s+persist-credentials: false")

    def test_trusted_root_flags(self):
        self.assertIn('--trusted-root "$GITHUB_WORKSPACE/trusted"', self.text)
        self.assertIn('--data-root "$GITHUB_WORKSPACE/head"', self.text)
        self.assertNotIn("--project-checks", self.text)
        self.assertIn("toolkit-src/toolkit", self.text)

    def test_timeout_minutes(self):
        self.assertRegex(self.text, r"(?m)^    timeout-minutes: 10$")

    def test_ref_validation_first_step(self):
        steps = self.text.split("    steps:\n", 1)[1]
        first = steps.split("\n      - name:", 2)[0] if steps.startswith("      - name:") else steps
        self.assertIn("Validate toolkit_ref", steps.split("uses:", 1)[0])
        self.assertIn("TOOLKIT_REF: ${{ inputs.toolkit_ref }}", steps.split("uses:", 1)[0])
        self.assertIn("[0-9a-f]{40}", steps.split("uses:", 1)[0])

    def test_uses_pinned_to_sha(self):
        uses = [l for l in self.lines if re.match(r"^\s*(- )?uses:", l)]
        self.assertTrue(uses)
        for l in uses:
            self.assertRegex(l, r"uses:\s*\S+@[0-9a-f]{40}(\s|$)")


if __name__ == "__main__":
    unittest.main()
