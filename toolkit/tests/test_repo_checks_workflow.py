"""The `repo checks` job of pr-checks.yml runs code of the PR head, so it holds no token."""
import os
import re
import unittest

WF = os.path.join(os.path.dirname(__file__), "..", "..", ".github", "workflows", "pr-checks.yml")


def job():
    with open(WF, encoding="utf-8") as f:
        return re.search(r"\n  checks:\n.*?(?=\n  [\w-]+:\n)", f.read(), re.S).group(0)


def step(name):
    return re.search(r"- name: %s.*?(?=\n      - name:|\n      #|\n  #|\Z)" % re.escape(name), job(), re.S).group(0)


class RepoChecks(unittest.TestCase):
    def test_the_job_has_no_token_and_only_reads_contents(self):
        text = job()
        self.assertNotIn("TOKEN", text.replace("no token", ""))
        self.assertNotIn("github.token", text)
        self.assertNotIn("pull-requests", text)
        self.assertNotIn("if:", text)

    def test_the_single_engine_check_steps_moved_to_pr_own_checks(self):
        self.assertNotIn("--context github", job())

    def test_own_checks_and_context_lint_run_blocking(self):
        self.assertIn("run: python3 scripts/check_own_checks.py", step("Every engine check runs here"))
        lint = step("Docs point at paths that exist")
        self.assertIn("--event weekly --context local --only any.context-lint", lint)
        self.assertIn('--trusted-root "$GITHUB_WORKSPACE" --data-root "$GITHUB_WORKSPACE"', lint)
        for text in (lint, step("Every engine check runs here")):
            self.assertNotIn("continue-on-error", text)
            self.assertNotIn("|| true", text)


class GuardTests(unittest.TestCase):
    def test_the_guard_hook_tests_run_in_the_required_job_without_a_token(self):
        self.assertIn("python3 -m unittest discover -s plugins/botvaerk-guard/hooks", step("Guard hook tests"))
        self.assertGreaterEqual(int(re.search(r"timeout-minutes: (\d+)", job()).group(1)), 15)
