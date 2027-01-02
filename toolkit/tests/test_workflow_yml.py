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

    def test_toolkit_ref_is_optional_only_in_botvaerk(self):
        m = re.search(r"^      toolkit_ref:\n((?:        .*\n)+)", self.text, re.M)
        self.assertIsNotNone(m)
        self.assertNotIn("required: true", m.group(1))
        self.assertRegex(m.group(1), r'default:\s*""')
        step = self.step("Validate toolkit_ref")
        self.assertIn('[ "$REPO" = "duroflex/botvaerk" ] || { echo "toolkit_ref is required', step)
        self.assertIn("exit 1", step)

    def test_empty_toolkit_ref_uses_the_base_engine_never_the_head(self):
        self.assertIn("if: inputs.toolkit_ref != '' || github.event_name == 'workflow_dispatch'\n        uses: actions/checkout", self.step("Checkout toolkit"))
        run = self.step("Run checks")
        self.assertIn("PYTHONPATH: ${{ github.workspace }}/${{ inputs.toolkit_ref != '' && 'toolkit-src' || 'trusted' }}/toolkit", run)
        self.assertNotIn("head/toolkit", self.text)

    def test_dispatch_reads_the_pr_with_trusted_code(self):
        step = self.step("Read the PR (dispatch)")
        self.assertIn("if: github.event_name == 'workflow_dispatch'\n", step)
        self.assertIn("PR: ${{ github.event.inputs.pr }}", step)
        self.assertIn("RUN_SHA: ${{ github.sha }}", step)
        self.assertIn("PYTHONPATH: ${{ github.workspace }}/toolkit-src/toolkit", step)
        self.assertIn("run: python3 -m botvaerk_checks pr-info", step)
        self.assertIn("ref: ${{ inputs.toolkit_ref || github.event.repository.default_branch }}", self.step("Checkout toolkit"))

    def step(self, name):
        m = re.search(r"- name: %s\n.*?(?=\n      - name:|\n      #|\Z)" % re.escape(name), self.text, re.S)
        self.assertIsNotNone(m, name)
        return m.group(0)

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
            self.assertIn(
                f"ref: ${{{{ github.event.pull_request.{sha}.sha || steps.pr.outputs.{sha} }}}}\n          path: {path}\n"
                "          persist-credentials: false", self.text)
        self.assertRegex(self.text, r"path: toolkit-src\n\s+persist-credentials: false")

    def test_trusted_root_flags(self):
        self.assertIn('--trusted-root "$GITHUB_WORKSPACE/trusted"', self.text)
        self.assertIn('--data-root "$GITHUB_WORKSPACE/head"', self.text)
        self.assertNotIn("--project-checks", self.text)
        self.assertIn("'toolkit-src' || 'trusted' }}/toolkit", self.text)

    def test_timeout_minutes(self):
        self.assertRegex(self.text, r"(?m)^    timeout-minutes: 10$")

    def test_ref_validation_first_step(self):
        steps = self.text.split("    steps:\n", 1)[1]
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
