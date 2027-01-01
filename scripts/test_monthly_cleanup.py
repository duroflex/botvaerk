import contextlib
import datetime
import io
import json
import os
import re
import subprocess
import tempfile
import unittest
from unittest import mock

import monthly_cleanup as mc
from tests.path_forge import over

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
WF = open(os.path.join(ROOT, ".github", "workflows", "reusable-monthly-cleanup.yml"), encoding="utf-8").read()


class FakeApi:
    def __init__(self, issues):
        self.issues, self.posts = issues, []

    def paginate(self, path):
        return self.issues

    def post(self, path, data=None):
        self.posts.append((path, data))


def tool_file(text, rc="1"):
    path = os.path.join(tempfile.mkdtemp(), "lint.json")
    for p, t in ((path, text), (path + ".rc", rc)):
        with open(p, "w") as f:
            f.write(t)
    return path


def rows(status, *findings):
    return json.dumps([{"status": status, "findings": list(findings)}])


class Lines(unittest.TestCase):
    def test_only_fail_rows_become_delete_or_fix_lines(self):
        mixed = json.dumps([{"status": "PASS", "findings": ["note"]}, {"status": "FAIL", "findings": ["a/b dead"]}])
        self.assertEqual(mc.lint_lines(tool_file(mixed)), ["`a/b dead`: delete or fix"])
        self.assertEqual(mc.lint_lines(tool_file(rows("PASS", "note"), "0")), [])

    def test_failed_or_empty_tool_is_not_checked(self):
        for text, rc in (("not json", "1"), ("", "0"), (rows("FAIL", "x"), "2")):
            self.assertIsNone(mc.lint_lines(tool_file(text, rc)))
        self.assertEqual(mc.render(None)[1].count(mc.NOT_CHECKED), 1)
        self.assertEqual(mc.render([])[1].count("Nothing to remove."), 1)

    def test_skip_reads_not_checked_with_reason(self):
        self.assertEqual(mc.lint_lines(tool_file(rows("SKIP", "no markdown files"), "0")), "Not checked: no markdown files")

    def test_escapes_mentions_links_backticks_and_refs(self):
        s = mc.safe("@octocat see [x](http://evil.example) `rm` #12 <b>")
        for bad in ("@o", "](h", "`", "#1", "<b>", "p://"):
            self.assertNotIn(bad, s)

    def test_body_is_truncated_with_a_count_and_full_text_kept(self):
        lines = [f"line {i} " + "x" * 200 for i in range(1000)]
        full, body = mc.render(lines)
        self.assertLess(len(body), 60000)
        self.assertRegex(body, r"\.\.\. \d+ more, see log$")
        self.assertIn("line 999", full)
        self.assertIn("clean-code.md", body)


class Main(unittest.TestCase):
    def run_main(self, issues, lint=None):
        api, out = FakeApi(issues), io.StringIO()
        with mock.patch.dict(os.environ, GITHUB_REPOSITORY="o/r", GITHUB_TOKEN="t"), \
                mock.patch.object(mc, "open_forge", lambda *a, **k: over(api)), contextlib.redirect_stdout(out):
            mc.main(["--lint", lint or ""])
        return api.posts, out.getvalue()

    def month(self):
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m")

    def test_skips_when_open_or_this_month_even_closed(self):
        self.assertEqual(self.run_main([{"title": "Monthly cleanup 2020-01", "state": "open"}])[0], [])
        self.assertEqual(self.run_main([{"title": f"Monthly cleanup {self.month()}", "state": "closed"}])[0], [])

    def test_old_closed_one_does_not_block_and_issue_is_labelled(self):
        posts, _ = self.run_main([{"title": "Monthly cleanup 2020-01", "state": "closed"}], tool_file(rows("FAIL", "a/b dead")))
        issue = [p for p in posts if p[0] == "issues"]
        self.assertEqual(len(issue), 1)
        self.assertRegex(issue[0][1]["title"], r"^Monthly cleanup \d{4}-\d{2}$")
        self.assertEqual(issue[0][1]["labels"], ["cleanup"])
        self.assertIn("a/b dead", issue[0][1]["body"])
        self.assertEqual(posts[0][0], "labels")

    def test_full_body_is_printed_before_truncation(self):
        lint = tool_file(json.dumps([{"status": "FAIL", "findings": [f"{i} " + "x" * 200 for i in range(1000)]}]))
        posts, out = self.run_main([], lint)
        self.assertIn("- `999 xxx", out)
        self.assertIn("see log", posts[-1][1]["body"])


class Workflow(unittest.TestCase):
    def test_reusable_only_and_least_privilege(self):
        on = WF.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
        self.assertEqual(re.findall(r"^  (\w+):", on, re.M), ["workflow_call"])
        self.assertRegex(WF, r"\npermissions: \{\}\n")
        self.assertEqual(re.findall(r"^\s+([\w-]+): write$", WF, re.M), ["issues"])

    def test_token_only_in_the_last_step(self):
        self.assertEqual(WF.count("github.token"), 1)
        self.assertGreater(WF.index("github.token"), WF.index("-m botvaerk_checks"))
        self.assertNotIn("${{", "".join(re.findall(r"run: \|\n((?:          .*\n)+)", WF)))

    def test_real_collect_command_lints_the_callers_project(self):
        m = re.search(r"- name: Collect context lint.*?working-directory: (\S+)\n        env:\n          PYTHONPATH: ([^\n]+)\n        run: \|\n((?:          [^\n]*\n)+)", WF, re.S)
        workdir, pythonpath, script = m.group(1), m.group(2), re.sub(r"^          ", "", m.group(3), flags=re.M)
        ws = os.path.realpath(tempfile.mkdtemp())
        proj = os.path.join(ws, "project")
        os.makedirs(os.path.join(proj, "scripts"))
        open(os.path.join(proj, "scripts", "present.py"), "w").close()
        with open(os.path.join(proj, "CLAUDE.md"), "w") as f:
            f.write("Run `scripts/missing.py` first.\n")
        subprocess.run(["git", "init", "-q", proj], check=True)
        subprocess.run(["git", "-C", proj, "add", "-A"], check=True)
        os.symlink(os.path.realpath(ROOT), os.path.join(ws, "botvaerk"))
        tmp = os.path.join(ws, "tmp")
        os.mkdir(tmp)
        env = {"PATH": os.environ["PATH"], "GITHUB_WORKSPACE": ws, "RUNNER_TEMP": tmp, "HOME": tmp,
               "PYTHONPATH": pythonpath.replace("${{ github.workspace }}", ws)}
        r = subprocess.run(["bash", "-e", "-c", script], cwd=os.path.join(ws, workdir), env=env, capture_output=True, text=True)
        out = os.path.join(tmp, "cleanup", "lint.json")
        self.assertTrue(os.path.exists(out), r.stderr)
        text = open(out).read()
        self.assertIn("scripts/missing.py", text)
        self.assertIn("FAIL", text)


if __name__ == "__main__":
    unittest.main()
