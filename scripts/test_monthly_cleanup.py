import json
import os
import re
import tempfile
import unittest
from unittest import mock

import monthly_cleanup as mc

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
WF = open(os.path.join(ROOT, ".github", "workflows", "monthly-cleanup.yml"), encoding="utf-8").read()
EXAMPLE = open(os.path.join(ROOT, "docs", "flow-report", "monthly-cleanup.yml.example"), encoding="utf-8").read()


class FakeApi:
    def __init__(self, open_issues):
        self.open_issues, self.posts = open_issues, []

    def paginate(self, path):
        return self.open_issues

    def post(self, path, data=None):
        self.posts.append((path, data))


class Collect(unittest.TestCase):
    def test_lint_findings_become_lines(self):
        raw = json.dumps([{"findings": ["README.md:3 dead path `x/y`"]}])
        self.assertEqual(len(mc.lint_lines(raw)), 1)
        self.assertEqual(mc.lint_lines(json.dumps([{"findings": []}])), [])
        self.assertEqual(mc.lint_lines(""), [])
        self.assertEqual(len(mc.lint_lines("not json")), 1)

    def test_doctor_failures_only(self):
        self.assertEqual(len(mc.doctor_lines("| a | PASS |\n| b | FAIL | no row\n")), 1)

    def test_waiver_matching_no_check_is_obsolete(self):
        with tempfile.TemporaryDirectory() as d:
            os.mkdir(os.path.join(d, ".botvaerk"))
            with open(os.path.join(d, ".botvaerk", "config.json"), "w") as f:
                json.dump({"waivers": {"build.old": "x", "any.*": "y"}}, f)
            lines = mc.waiver_lines(d, ["any.context-lint"])
        self.assertEqual(len(lines), 1)
        self.assertIn("build.old", lines[0])

    def test_empty_month_says_so(self):
        self.assertIn("Nothing to remove.", mc.render([("A", [])]))


class Main(unittest.TestCase):
    def run_main(self, open_issues):
        api = FakeApi(open_issues)
        orig, mc.Api = mc.Api, lambda *a, **k: api
        try:
            with mock.patch.dict(os.environ, GITHUB_REPOSITORY="o/r", GITHUB_TOKEN="t"), tempfile.TemporaryDirectory() as d:
                mc.main(["--root", d])
        finally:
            mc.Api = orig
        return api.posts

    def test_skips_when_an_open_one_exists(self):
        self.assertEqual(self.run_main([{"title": "Monthly cleanup 2026-11"}]), [])

    def test_creates_one_labelled_issue(self):
        posts = [p for p in self.run_main([{"title": "Other"}]) if p[0] == "issues"]
        self.assertEqual(len(posts), 1)
        self.assertRegex(posts[0][1]["title"], r"^Monthly cleanup \d{4}-\d{2}$")
        self.assertEqual(posts[0][1]["labels"], ["cleanup"])


class WorkflowFiles(unittest.TestCase):
    def test_reusable_only_and_least_privilege(self):
        on = WF.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
        self.assertEqual(re.findall(r"^  (\w+):", on, re.M), ["workflow_call"])
        self.assertRegex(WF, r"\npermissions: \{\}\n")
        self.assertEqual(re.findall(r"^\s+([\w-]+): write$", WF, re.M), ["issues"])

    def test_actions_pinned_and_toolkit_ref_is_the_called_sha(self):
        for u in re.findall(r"^\s+(?:- )?uses: (\S+)", WF + EXAMPLE, re.M):
            self.assertRegex(u, r"@([0-9a-f]{40}|<botvaerk-commit-sha>)$")
        self.assertIn("ref: ${{ job.workflow_sha }}", WF)

    def test_token_only_in_the_last_step(self):
        self.assertEqual(WF.count("github.token"), 1)
        self.assertGreater(WF.index("github.token"), WF.index("python3 -m botvaerk_checks"))
        self.assertNotIn("${{", "".join(re.findall(r"run: \|\n((?:          .*\n)+)", WF)))

    def test_example_caller_has_monthly_cron(self):
        self.assertRegex(EXAMPLE, r'cron: "\d+ \d+ 1 \* \*"')
        self.assertIn("issues: write", EXAMPLE)


if __name__ == "__main__":
    unittest.main()
