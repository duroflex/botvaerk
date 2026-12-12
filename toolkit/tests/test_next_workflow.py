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
        self.text = read(".github", "workflows", "next-bot.yml")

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


if __name__ == "__main__":
    unittest.main()
