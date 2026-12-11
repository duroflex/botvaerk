import datetime
import json
import os
import re
import subprocess
import tempfile
import unittest
from unittest import mock

import monthly_cleanup as mc

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
WF = open(os.path.join(ROOT, ".github", "workflows", "monthly-cleanup.yml"), encoding="utf-8").read()
EXAMPLE = open(os.path.join(ROOT, "docs", "flow-report", "monthly-cleanup.yml.example"), encoding="utf-8").read()


class FakeApi:
    def __init__(self, issues, label_error=None):
        self.issues, self.posts, self.label_error = issues, [], label_error

    def paginate(self, path):
        return self.issues

    def post(self, path, data=None):
        if path == "labels" and self.label_error:
            raise self.label_error
        self.posts.append((path, data))


def project(waivers, files=None):
    d = tempfile.mkdtemp()
    os.mkdir(os.path.join(d, ".botvaerk"))
    with open(os.path.join(d, ".botvaerk", "config.json"), "w") as f:
        json.dump({"waivers": waivers}, f)
    for name, text in (files or {}).items():
        os.makedirs(os.path.dirname(os.path.join(d, name)), exist_ok=True)
        with open(os.path.join(d, name), "w") as f:
            f.write(text)
    return d


def inventory(*ids):
    d = tempfile.mkdtemp()
    for i in ids:
        with open(os.path.join(d, i + ".json"), "w") as f:
            json.dump({"id": i}, f)
    return d


class Collect(unittest.TestCase):
    def test_lint_findings_become_lines(self):
        raw = json.dumps([{"findings": ["README.md:3 dead path x/y"]}])
        self.assertEqual(len(mc.lint_lines(raw)), 1)
        self.assertEqual(mc.lint_lines(json.dumps([{"findings": []}])), [])

    def test_unreadable_lint_is_not_checked(self):
        self.assertIsNone(mc.lint_lines("not json"))
        self.assertIsNone(mc.lint_lines(None))

    def test_doctor_reports_only_failed_rows_with_real_format(self):
        raw = json.dumps([{"status": "PASS", "findings": []},
                          {"status": "FAIL", "findings": ["Step 'a.b' (any) has no registered check 'x'; add the check or an owner waiver in .botvaerk/config.json."]}])
        lines = mc.doctor_lines(raw)
        self.assertEqual(len(lines), 1)
        self.assertIn("a.b", lines[0])
        self.assertIsNone(mc.doctor_lines("| a | FAIL |"))

    def test_waiver_for_inventory_step_id_is_kept(self):
        d = project({"build.old": "x", "any.*": "y", "monthly.cleanup": "planned step", "step.*": "z"})
        lines = mc.waiver_lines(d, ["any.context-lint"], inventory("monthly.cleanup", "step.one"))
        self.assertEqual(len(lines), 1)
        self.assertIn("build.old", lines[0])

    def test_empty_check_list_is_not_checked_not_every_waiver(self):
        self.assertIsNone(mc.waiver_lines(project({"a.b": "x"}), [], inventory("a.b")))

    def test_tool_output_needs_exit_code_0_or_1_and_text(self):
        d = tempfile.mkdtemp()
        f = os.path.join(d, "x.txt")
        with open(f, "w") as o:
            o.write("out")
        self.assertIsNone(mc.tool_output(f))  # no .rc
        for rc, ok in (("0", True), ("1", True), ("2", False), ("127", False)):
            with open(f + ".rc", "w") as o:
                o.write(rc)
            self.assertEqual(mc.tool_output(f) is not None, ok, rc)
        with open(f, "w") as o:
            o.write("")
        self.assertIsNone(mc.tool_output(f))

    def test_not_checked_never_reads_as_nothing_to_remove(self):
        body = mc.render([("A", None), ("B", [])])
        self.assertEqual(body.count(mc.NOT_CHECKED), 1)
        self.assertEqual(body.count("Nothing to remove."), 1)

    def test_escapes_mentions_links_backticks_and_refs(self):
        s = mc.safe("@octocat see [x](http://evil.example) `rm` #12 <b>")
        for bad in ("@o", "](h", "`", "#1", "<b>", "p://"):
            self.assertNotIn(bad, s)
        lines = mc.doctor_lines(json.dumps([{"status": "FAIL", "findings": ["@octocat `x`"]}]))
        self.assertNotIn("@o", lines[0])

    def test_body_is_truncated_with_a_count(self):
        body = mc.render([("A", [f"line {i} " + "x" * 200 for i in range(1000)])])
        self.assertLess(len(body), 60000)
        self.assertRegex(body, r"\.\.\. \d+ more, see log$")

    def test_script_heuristic_uses_whole_names_and_imports(self):
        files = {"scripts/lonely.py": "", "scripts/used.py": "", "scripts/lib.py": "", "scripts/check.py": "",
                 "a.yml": "run: python3 scripts/used.py\n", "b.py": "import lib\n", "c.md": "see mycheck.py and the word check\n"}
        d = project({}, files)
        subprocess.run(["git", "init", "-q", d], check=True)
        subprocess.run(["git", "-C", d, "add", "-A"], check=True)
        out = " ".join(mc.script_lines(d))
        self.assertIn("lonely.py", out)
        self.assertIn("check.py", out)  # only mycheck.py and a bare word are mentioned
        self.assertNotIn("used.py", out.replace("lonely", ""))
        self.assertNotIn("lib.py", out)

    def test_script_lines_not_checked_outside_git(self):
        self.assertIsNone(mc.script_lines(tempfile.mkdtemp()))


class Main(unittest.TestCase):
    def run_main(self, issues, label_error=None):
        api = FakeApi(issues, label_error)
        orig, mc.Api = mc.Api, lambda *a, **k: api
        try:
            with mock.patch.dict(os.environ, GITHUB_REPOSITORY="o/r", GITHUB_TOKEN="t"), tempfile.TemporaryDirectory() as d:
                mc.main(["--root", d])
        finally:
            mc.Api = orig
        return api.posts

    def month(self):
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m")

    def test_skips_when_an_open_one_exists(self):
        self.assertEqual(self.run_main([{"title": "Monthly cleanup 2020-01", "state": "open"}]), [])

    def test_skips_when_this_month_exists_even_closed(self):
        self.assertEqual(self.run_main([{"title": f"Monthly cleanup {self.month()}", "state": "closed"}]), [])

    def test_old_closed_one_does_not_block(self):
        posts = [p for p in self.run_main([{"title": "Monthly cleanup 2020-01", "state": "closed"}]) if p[0] == "issues"]
        self.assertEqual(len(posts), 1)

    def test_creates_one_labelled_issue(self):
        posts = [p for p in self.run_main([{"title": "Other", "state": "open"}]) if p[0] == "issues"]
        self.assertEqual(len(posts), 1)
        self.assertRegex(posts[0][1]["title"], r"^Monthly cleanup \d{4}-\d{2}$")
        self.assertEqual(posts[0][1]["labels"], ["cleanup"])

    def test_label_error_warns_and_still_creates_the_issue(self):
        posts = self.run_main([], label_error=RuntimeError("403"))
        self.assertEqual([p[0] for p in posts], ["issues"])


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

    def test_workflow_guards_empty_sha_and_keeps_exit_codes(self):
        self.assertRegex(WF, r'if \[ -z "\$TOOLKIT_REF" \]')
        self.assertNotIn("|| true", WF)
        for f in ("lint.json", "doctor.json", "checks.txt"):
            self.assertIn(f'"$out/{f}.rc"', WF)


if __name__ == "__main__":
    unittest.main()
