"""The base-branch step of repo-checks.yml judges a PR with the BASE commit's rules and code."""
import os
import re
import unittest

WF = os.path.join(os.path.dirname(__file__), "..", "..", ".github", "workflows", "repo-checks.yml")


def step():
    text = open(WF, encoding="utf-8").read()
    m = re.search(r"- name: Base branch allowed.*?(?=\n      - name:|\Z)", text, re.S)
    assert m, "base branch step missing"
    return m.group(0)


class BaseStepTrust(unittest.TestCase):
    def test_runs_base_toolkit_not_head(self):
        s = step()
        # runs from the base checkout's toolkit directory; no PYTHONPATH pointing into the head checkout
        self.assertIn("working-directory: trusted-base/toolkit", s)
        self.assertNotIn("PYTHONPATH", s)

    def test_trusted_root_is_base_checkout(self):
        s = step()
        self.assertIn("--trusted-root \"$GITHUB_WORKSPACE/trusted-base\"", s)
        self.assertNotIn("--trusted-root .", s)

    def test_reads_real_pr_via_github_context_no_fixture(self):
        s = step()
        self.assertIn("--context github", s)
        self.assertNotIn("--fixture", s)
        self.assertIn("GH_TOKEN: ${{ github.token }}", s)
        text = open(WF, encoding="utf-8").read()
        self.assertRegex(text, r"permissions:\n      contents: read\n      pull-requests: read\n")

    def test_base_checkout_precedes_step_and_uses_base_sha(self):
        text = open(WF, encoding="utf-8").read()
        self.assertIn("ref: ${{ github.event.pull_request.base.sha }}", text)
        self.assertIn("path: trusted-base", text)
        self.assertLess(text.index("path: trusted-base"), text.index("Base branch allowed"))
