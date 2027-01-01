"""Wiring tests of the merge bot workflow files (text checks, standard library only)."""
import os
import re
import subprocess
import unittest


from botvaerk_merge import common

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")


def read(*path):
    with open(os.path.join(ROOT, *path), encoding="utf-8") as f:
        return f.read()


class MergeBotWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.text = read(".github", "workflows", "reusable-merge-bot.yml")

    def test_only_workflow_call_and_no_permissions_at_the_top(self):
        on = self.text.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
        self.assertEqual(re.findall(r"^  (\w+):", on, re.M), ["workflow_call"])
        self.assertIn("\npermissions: {}\n", self.text)
        self.assertNotRegex(self.text, r"(?m)^\s*(?:on:|\s+)pull_request(?:_target)?:")

    def test_the_concurrency_group_is_the_one_of_before_the_rename(self):
        # a queue run of the old workflow file must never overlap one of this file; may change in 2.0
        self.assertIn("      group: next-bot-${{ inputs.action == 'watch' && 'watch' || 'write' }}-${{ github.repository }}\n"
                      "      cancel-in-progress: false\n", self.text)

    def test_job_holds_the_four_minimum_rights_and_nothing_else(self):
        job = self.text.split("    permissions:\n", 1)[1].split("    steps:", 1)[0]
        self.assertEqual(re.findall(r"^\s+([\w-]+): (\w+)", job, re.M),
                         [("contents", "write"), ("pull-requests", "write"), ("issues", "write"), ("actions", "write")])

    def test_script_comes_from_the_pinned_toolkit_and_the_checkout_keeps_no_token(self):
        self.assertIn("repository: duroflex/botvaerk", self.text)
        self.assertIn("ref: ${{ inputs.toolkit_ref }}", self.text)
        self.assertEqual(self.text.count("persist-credentials: false"), self.text.count("actions/checkout@"))
        for use in re.findall(r"uses:\s*(\S+)", self.text):
            self.assertRegex(use, r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")

    def test_no_expression_inside_the_run_script(self):
        run = self.text.split("        run: ", 1)[1]
        self.assertNotIn("${{", run.splitlines()[0])

    def test_job_timeout_covers_the_group_timeout_with_room_for_several_groups(self):
        job = int(re.search(r"timeout-minutes: (\d+)", self.text)[1])
        default = int(re.search(r"timeout_minutes:.*?default: \"(\d+)\"", self.text, re.S)[1])
        self.assertEqual(default, common.load_cfg({"INPUT_BASE": "main", "INPUT_TRUNK": "true"})["timeout_minutes"])
        self.assertGreaterEqual(job, 3 * default)   # a run that is cut leaves only a temp branch; nothing lands half


def evaluates(expr, event, head_branch=""):
    """Evaluate the small subset of the Actions expression language the callers use (test-only)."""
    py = re.sub(r"startsWith\(([^,]+),\s*'([^']*)'\)", r"str(\1).startswith('\2')", expr)
    py = py.replace("github.event.workflow_run.head_branch", "HB").replace("github.event_name", "EV")
    py = re.sub(r"!(?!=)", " not ", py.replace("&&", " and ").replace("||", " or "))
    return eval(py, {}, {"EV": event, "HB": head_branch})   # noqa: S307  (our own example file)


def caller_if(job):
    caller = read(".github", "workflows", "merge-bot.yml")
    return re.search(r"(?m)^  %s:\n(?:    #.*\n)*    if: (.*)$" % job, caller)[1]


def evaluates(expr, event, head_branch="", path=""):
    """Evaluate the small subset of the Actions expression language the caller uses (test-only)."""
    expr = expr.replace("format('refs/heads/{0}', github.event.repository.default_branch)", "'refs/heads/main'")
    py = re.sub(r"startsWith\(([^,]+),\s*'([^']*)'\)", r"str(\1).startswith('\2')", expr)
    py = py.replace("github.event.workflow_run.head_branch", "HB").replace("github.event_name", "EV")
    py = py.replace("github.event.inputs.only", "ONLY").replace("github.ref", "REF").replace("github.event.workflow_run.path", "PATH")
    py = re.sub(r"contains\(PATH,\s*'([^']*)'\)", r"('\1' in PATH)", py)
    py = re.sub(r"!(?!=)", " not ", py.replace("&&", " and ").replace("||", " or "))
    return eval(py, {}, {"EV": event, "HB": head_branch, "ONLY": "", "PATH": path, "REF": "refs/heads/main"})   # noqa: S307  (our own file)


class MergeCallerWakeTest(unittest.TestCase):
    """After a landing the queue stops until woken: the wake is a workflow_dispatch of the caller, which runs both jobs."""

    def test_a_dispatch_runs_the_queue_and_the_watch(self):
        self.assertTrue(evaluates(caller_if("queue"), "workflow_dispatch"))
        self.assertTrue(evaluates(caller_if("watch"), "workflow_dispatch"))

    def test_the_workflow_run_list_holds_the_name_of_every_release_workflow(self):
        text = read(".github", "workflows", "merge-bot.yml")
        listed = re.findall(r'"([^"]+)"', re.search(r"^    workflows: \[(.*)\]$", text, re.M).group(1))
        files = {f for v in re.findall(r"^      release_workflows: ([^#\n]+)", text, re.M) for f in re.split(r"[,\s]+", v) if f}
        self.assertTrue(files)
        for file in files:
            name = re.search(r'^name: "?(.*?)"?\s*$', read(".github", "workflows", file), re.M).group(1)
            self.assertIn(name, listed)

    def test_no_file_uses_the_old_name_of_the_release_button(self):
        old = ": ".join(("Release", "Cut"))
        skip = ("CHANGELOG.md", "changelog.d/", "toolkit/tests/test_build_workflow_names.py")
        files = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split("\0")
        found = []
        for path in files:
            if path and not path.startswith(skip) and os.path.isfile(os.path.join(ROOT, path)):
                with open(os.path.join(ROOT, path), encoding="utf-8", errors="ignore") as f:
                    if old in f.read():
                        found.append(path)
        self.assertEqual(found, [])

    def test_loop_protection_runs_on_main_and_main_test_do_not_start_the_queue(self):
        self.assertFalse(evaluates(caller_if("queue"), "workflow_run", "main"))
        self.assertFalse(evaluates(caller_if("queue"), "workflow_run", "main-test/3"))
        self.assertTrue(evaluates(caller_if("queue"), "workflow_run", "claude/feat-1-x"))
        self.assertTrue(evaluates(caller_if("watch"), "workflow_run", "main"))
        self.assertFalse(evaluates(caller_if("watch"), "workflow_run", "main-test/3"))

    def test_the_docs_say_how_to_wake_it_and_the_snippet_passes_the_reusables_rules(self):
        docs = read("toolkit", "docs", "trunk-flow.md")
        reusable = read(".github", "workflows", "reusable-wake-merge-bot.yml")
        for needle in ("reusable-wake-merge-bot.yml@", "bot_workflow: merge-bot.yml", "workflow_dispatch", "actions: write",
                       "after a landing the queue stops until something wakes it"):
            self.assertIn(needle, docs)
        rule = re.search(r'\[\[ "\$BOT" =~ \^(.+)\$ \]\]', reusable)[1]
        self.assertRegex("merge-bot.yml", "^" + rule + "$")
        self.assertRegex(re.search(r"(?m)^      pr: '([^']*)'", docs)[1], r"^[0-9]{1,9}$")

    def test_the_freeze_limit_is_an_input_of_the_workflow(self):
        text = read(".github", "workflows", "reusable-merge-bot.yml")
        self.assertIn("freeze_timeout_minutes:", text)
        self.assertIn("INPUT_FREEZE_TIMEOUT_MINUTES: ${{ inputs.freeze_timeout_minutes }}", text)
        self.assertEqual(common.load_cfg({"INPUT_BASE": "main", "INPUT_TRUNK": "true"})["freeze_timeout_minutes"], 90)

if __name__ == "__main__":
    unittest.main()
