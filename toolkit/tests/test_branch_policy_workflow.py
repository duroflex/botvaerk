import re
import unittest
from pathlib import Path

WF = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "pr-branch-policy.yml"


class BranchPolicyWorkflow(unittest.TestCase):
    def setUp(self):
        self.text = WF.read_text(encoding="utf-8")
        self.lines = self.text.splitlines()

    def test_name_and_job_name(self):
        self.assertRegex(self.text, r'(?m)^name: "PR: Branch policy"$')
        self.assertRegex(self.text, r"(?m)^    name: branch policy$")

    def test_triggers(self):
        for t in ("pull_request", "workflow_dispatch", "workflow_call"):
            self.assertRegex(self.text, rf"(?m)^  {t}:")

    def test_workflow_permissions_empty(self):
        self.assertRegex(self.text, r"(?m)^permissions: \{\}\s*$")

    def test_job_permissions_exact(self):
        m = re.search(r"(?m)^    permissions:\n((?:      .*\n)+)", self.text)
        self.assertIsNotNone(m)
        perms = {}
        for line in m.group(1).splitlines():
            k, v = line.split("#")[0].strip().split(":", 1)
            perms[k.strip()] = v.strip()
        self.assertEqual(perms, {"contents": "read", "pull-requests": "read", "issues": "read"})

    def test_no_expression_in_run_blocks(self):
        in_run, indent = False, 0
        for line in self.lines:
            stripped = line.lstrip()
            cur = len(line) - len(stripped)
            if in_run and stripped and cur <= indent:
                in_run = False
            if in_run:
                self.assertNotIn("${{", line)
            m = re.match(r"^(\s*)(?:- )?run:\s*(.*)$", line)
            if m and not in_run:
                if m.group(2) in ("|", ">", "|-", ">-"):
                    in_run, indent = True, len(m.group(1)) + (2 if stripped.startswith("- ") else 0)
                else:
                    self.assertNotIn("${{", m.group(2))


if __name__ == "__main__":
    unittest.main()
