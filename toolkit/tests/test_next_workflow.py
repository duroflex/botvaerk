"""Wiring tests of the `next` flow files (text checks, standard library only) and its `build.base-allowed` rules."""
import os
import re
import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_base_allowed import BaseAllowed
from botvaerk_checks.context.fixture import FixtureContext

from botvaerk_next import common

from .helpers import pr

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")


def read(*path):
    with open(os.path.join(ROOT, *path), encoding="utf-8") as f:
        return f.read()


NEXT_RULES = {"params": {"build.base-allowed": {"allowed_bases": [
    {"head": "claude/*", "bases": ["next"]}, {"head": "next", "bases": ["main"]}]}}}


def allowed(head, base):
    data = pr(head)
    data["pr"].update(base_ref=base)
    data["config"] = NEXT_RULES
    return BaseAllowed().run(FixtureContext(data)).status


class BaseAllowedForNextTest(unittest.TestCase):
    """No branch name is built in: `next` comes from the project's config only."""

    def test_agent_prs_go_to_next_and_next_goes_to_main(self):
        self.assertEqual(allowed("claude/feat-1-x", "next"), Status.PASS)
        self.assertEqual(allowed("next", "main"), Status.PASS)

    def test_everything_else_is_refused(self):
        for head, base in (("claude/feat-1-x", "main"), ("claude/feat-1-x", "claude/feat-2-y"), ("next", "next"),
                           ("claude/feat-1-x", "batch/1"), ("main", "next")):
            self.assertEqual(allowed(head, base), Status.FAIL, (head, base))


class NextBotWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.text = read(".github", "workflows", "reusable-next-bot.yml")

    def test_only_workflow_call_and_no_permissions_at_the_top(self):
        on = self.text.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
        self.assertEqual(re.findall(r"^  (\w+):", on, re.M), ["workflow_call"])
        self.assertIn("\npermissions: {}\n", self.text)
        self.assertNotRegex(self.text, r"(?m)^\s*(?:on:|\s+)pull_request(?:_target)?:")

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

    def test_example_caller_never_uses_pull_request_triggers(self):
        caller = read("examples", "merge-bot", "next-bot-caller.yml")
        self.assertNotRegex(caller, r"(?m)^  pull_request(?:_target)?:")
        self.assertIn("workflow_run:", caller)
        self.assertEqual(len(re.findall(r"@<pinned-sha-or-tag>", caller)), 3)

    def test_every_action_of_the_example_callers_is_one_the_bot_has(self):
        from botvaerk_next.__main__ import ACTIONS
        caller = read("examples", "merge-bot", "next-bot-caller.yml")
        used = re.findall(r"^\s+action: (\S+)", caller, re.M)
        self.assertEqual(sorted(used), sorted(ACTIONS))   # each action once, none unknown
        self.assertNotRegex(caller, r"\bff\b")

    def test_job_timeout_covers_the_group_timeout_with_room_for_several_groups(self):
        job = int(re.search(r"timeout-minutes: (\d+)", self.text)[1])
        default = int(re.search(r"timeout_minutes:.*?default: \"(\d+)\"", self.text, re.S)[1])
        self.assertEqual(default, common.load_cfg({"INPUT_BASE": "next"})["timeout_minutes"])
        self.assertGreaterEqual(job, 3 * default)   # a run that is cut leaves only a temp branch; nothing lands half


def caller_if(job):
    caller = read("examples", "merge-bot", "next-bot-caller.yml")
    return re.search(r"(?m)^  %s:\n(?:    #.*\n)*    if: (.*)$" % job, caller)[1]


def evaluates(expr, event, head_branch=""):
    """Evaluate the small subset of the Actions expression language the callers use (test-only)."""
    py = re.sub(r"startsWith\(([^,]+),\s*'([^']*)'\)", r"str(\1).startswith('\2')", expr)
    py = py.replace("github.event.workflow_run.head_branch", "HB").replace("github.event_name", "EV")
    py = re.sub(r"!(?!=)", " not ", py.replace("&&", " and ").replace("||", " or "))
    return eval(py, {}, {"EV": event, "HB": head_branch})   # noqa: S307  (our own example file)


class NextCallerWakeTest(unittest.TestCase):
    """After a landing the queue stops until woken: the wake is a workflow_dispatch of the caller, which runs both jobs."""

    def test_a_dispatch_runs_the_queue_and_the_watch_but_not_the_sync(self):
        self.assertTrue(evaluates(caller_if("queue"), "workflow_dispatch"))
        self.assertTrue(evaluates(caller_if("watch"), "workflow_dispatch"))
        self.assertFalse(evaluates(caller_if("sync"), "workflow_dispatch"))

    def test_loop_protection_stays_workflow_run_events_of_next_do_not_start_the_queue(self):
        self.assertFalse(evaluates(caller_if("queue"), "workflow_run", "next"))
        self.assertFalse(evaluates(caller_if("queue"), "workflow_run", "next-test/3"))
        self.assertTrue(evaluates(caller_if("queue"), "workflow_run", "claude/feat-1-x"))
        self.assertTrue(evaluates(caller_if("watch"), "workflow_run", "next"))
        self.assertFalse(evaluates(caller_if("watch"), "workflow_run", "next-test/3"))
        self.assertFalse(evaluates(caller_if("queue"), "push"))
        self.assertTrue(evaluates(caller_if("sync"), "push"))

    def test_the_caller_and_the_docs_say_how_to_wake_it(self):
        caller = read("examples", "merge-bot", "next-bot-caller.yml")
        docs = read("toolkit", "docs", "next-flow.md")
        for text in (caller, docs):
            for needle in ("reusable-wake-merge-bot.yml", "bot_workflow", "workflow_dispatch"):
                self.assertIn(needle, text)
        self.assertIn("after a\nlanding the queue stops until something wakes it", docs)
        self.assertNotIn("woken again after", docs)

    def test_the_freeze_limit_is_an_input_of_the_workflow(self):
        text = read(".github", "workflows", "reusable-next-bot.yml")
        self.assertIn("freeze_timeout_minutes:", text)
        self.assertIn("INPUT_FREEZE_TIMEOUT_MINUTES: ${{ inputs.freeze_timeout_minutes }}", text)
        self.assertEqual(common.load_cfg({"INPUT_BASE": "next"})["freeze_timeout_minutes"], 90)

    def test_the_release_freeze_is_an_input_of_the_workflow_default_on(self):
        text = read(".github", "workflows", "reusable-next-bot.yml")
        self.assertIn("freeze_while_release_pr_ready:", text)
        self.assertIn("INPUT_FREEZE_WHILE_RELEASE_PR_READY: ${{ inputs.freeze_while_release_pr_ready }}", text)
        self.assertIn('default: "true"', text.split("freeze_while_release_pr_ready:")[1].split("runs_on:")[0])


if __name__ == "__main__":
    unittest.main()


class NextWakeJobSnippetTest(unittest.TestCase):
    """The copy-paste wake job (examples/merge-bot/next-wake-job.yml) must really wake the bot for `next`."""

    text = read("examples", "merge-bot", "next-wake-job.yml")
    reusable = read(".github", "workflows", "reusable-wake-merge-bot.yml")

    def cond(self):
        return re.search(r"(?m)^    if: \$\{\{ (.*) \}\}$", self.text)[1]

    def test_the_condition_holds_for_a_dispatch_on_next_only(self):
        expr = self.cond()
        def ev(event, ref):
            py = re.sub(r"startsWith\(([^,]+),\s*'([^']*)'\)", r"str(\1).startswith('\2')", expr)
            py = py.replace("github.event_name", "EV").replace("github.ref_name", "REF").replace("!cancelled()", "True")
            py = re.sub(r"!(?!=)", " not ", py.replace("&&", " and ").replace("||", " or "))
            return eval(py, {}, {"EV": event, "REF": ref})   # noqa: S307  (our own example file)
        self.assertTrue(ev("workflow_dispatch", "next"))
        self.assertTrue(ev("workflow_dispatch", "next-test/5"))
        self.assertFalse(ev("pull_request", "next"))
        self.assertFalse(ev("pull_request", "claude/feat-1-x"))
        self.assertFalse(ev("workflow_dispatch", "main"))
        self.assertFalse(ev("workflow_dispatch", "nextgen"))
        self.assertNotIn("inputs.pr", expr)   # the bot dispatches without inputs

    def test_pr_passes_the_reusables_digit_rule_and_the_rest_matches(self):
        rule = re.search(r'\[\[ "\$PR" =~ \^(\[0-9\]\{1,9\})\$ \]\]', self.reusable)
        self.assertTrue(rule, "the reusable's pr validation changed: update the snippet")
        pr = re.search(r"(?m)^      pr: '([^']*)'", self.text)[1]
        self.assertRegex(pr, r"^[0-9]{1,9}$")
        self.assertRegex(self.text, r"(?m)^      bot_workflow: next-bot\.yml$")
        bot_rule = re.search(r'\[\[ "\$BOT" =~ \^(.+)\$ \]\]', self.reusable)[1]
        self.assertRegex("next-bot.yml", "^" + bot_rule + "$")
        self.assertRegex(self.text, r"(?m)^      actions: write")
        self.assertEqual(len(re.findall(r"(?m)^      \w+: (?:read|write)", self.text)), 1)   # actions: write only
        self.assertIn("reusable-wake-merge-bot.yml@", self.text)

    def test_the_docs_carry_the_same_job(self):
        docs = read("toolkit", "docs", "next-flow.md")
        for line in (self.cond(), "pr: '0'", "bot_workflow: next-bot.yml", "actions: write"):
            self.assertIn(line, docs)
