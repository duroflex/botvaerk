"""pr-own-checks.yml: Botvaerk runs its checks through the reusable workflow that projects call, and the bots require it."""
import os
import unittest

from botvaerk_checks import runner
from botvaerk_checks.lib import rules

WF = os.path.join(os.path.dirname(__file__), "..", "..", ".github", "workflows")
NAME = "own checks / toolkit pr"


def read(name):
    with open(os.path.join(WF, name), encoding="utf-8") as f:
        return f.read()


class OwnChecks(unittest.TestCase):
    def setUp(self):
        self.text = read("pr-own-checks.yml")
        self.wf = rules.load_workflow(self.text)

    def test_calls_the_local_reusable_workflow_with_no_pin_and_no_condition(self):
        self.assertEqual(list(self.wf["jobs"]), ["own-checks"])
        job = self.wf["jobs"]["own-checks"]
        self.assertEqual(set(job), {"name", "permissions", "uses"})
        self.assertEqual(job["uses"], "./.github/workflows/reusable-toolkit-pr.yml")
        self.assertEqual(job["permissions"], {"contents": "read", "pull-requests": "read", "issues": "read"})
        self.assertRegex(self.text, r"(?m)^permissions: \{\}$")

    def test_runs_again_when_a_draft_becomes_ready_and_on_dispatch_with_pr(self):
        self.assertIn("types: [opened, edited, reopened, synchronize, ready_for_review]", self.text)
        self.assertRegex(self.text, r"workflow_dispatch:\n    inputs:\n      pr:\n")
        self.assertIn('run-name: "PR: Own checks #${{ inputs.pr || github.event.pull_request.number }}"', self.text)

    def test_cancels_only_the_older_run_of_the_same_pr(self):
        self.assertEqual(self.wf["concurrency"]["cancel-in-progress"], "true")
        self.assertIn("github.event.pull_request.number || inputs.pr", self.wf["concurrency"]["group"])

    def test_counts_as_wired_for_the_pr_checks(self):
        checks = {c.id: c for c in runner.discover(project_dir="/nonexistent")}
        for cid in ("build.pr-closes", "build.base-allowed", "validate.qa-report"):
            with self.subTest(cid):
                self.assertEqual(rules.wired_workflows(cid, checks[cid], {"w.yml": self.text}, "duroflex/botvaerk"), ["w.yml"])

    def test_the_bots_require_wake_on_and_dispatch_it(self):
        bot = rules.load_workflow(read("merge-bot.yml"))
        self.assertIn(NAME, bot["jobs"]["queue"]["with"]["pr_checks"].split("\n"))
        self.assertIn('"PR: Own checks"', bot["on"]["workflow_run"]["workflows"])
        refresh = rules.load_workflow(read("merge-refresh-prs.yml"))
        self.assertIn('"PR: Own checks"', refresh["on"]["workflow_run"]["workflows"])
        self.assertIn("pr-own-checks.yml", refresh["jobs"]["refresh"]["with"]["dispatch_pr_workflows"].split("\n"))


if __name__ == "__main__":
    unittest.main()
