"""Every job of Botvaerk's own next flow stays off until the repo variable NEXT_FLOW is 'on' (#219)."""
import os
import unittest

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

WF = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".github", "workflows")
SWITCH = "vars.NEXT_FLOW == 'on'"


def load(name):
    with open(os.path.join(WF, name), encoding="utf-8") as f:
        return yaml.safe_load(f)


@unittest.skipIf(yaml is None, "PyYAML not installed")
class NextFlowSwitch(unittest.TestCase):
    def test_next_bot_jobs_check_the_switch(self):
        jobs = load("botvaerk-next-bot.yml")["jobs"]
        self.assertTrue(jobs)
        for name, job in jobs.items():
            self.assertIn(SWITCH, str(job.get("if", "")), f"botvaerk-next-bot.yml job {name}")

    def test_wake_next_jobs_check_the_switch(self):
        for wf in ("repo-checks.yml", "changelog-fragments.yml", "secret-scan.yml"):
            job = load(wf)["jobs"].get("wake-next")
            self.assertIsNotNone(job, f"{wf} has no wake-next job")
            self.assertIn(SWITCH, str(job.get("if", "")), f"{wf} wake-next")

    def test_dispatch_is_default_branch_only(self):
        jobs = load("botvaerk-next-bot.yml")["jobs"]
        for name in ("queue", "watch"):
            self.assertIn("default_branch", jobs[name]["if"], name)

    def test_release_pr_workflow_is_gated_and_dispatch_only(self):
        wf = load("botvaerk-release-pr.yml")
        on = wf.get("on", wf.get(True))
        self.assertEqual(list(on), ["workflow_dispatch"])
        self.assertEqual(wf["permissions"], {})
        for name, job in wf["jobs"].items():
            self.assertIn(SWITCH, str(job.get("if", "")), f"botvaerk-release-pr.yml job {name}")

    def test_next_bot_dispatches_release_pr(self):
        job = load("botvaerk-next-bot.yml")["jobs"]["release-pr"]
        self.assertEqual(job["needs"], ["queue", "watch"])
        self.assertEqual(job["permissions"], {"actions": "write"})
        self.assertIn("botvaerk-release-pr.yml/dispatches", str(job["steps"]))
        self.assertIn("needs.watch.result != 'failure'", job["if"])
        self.assertIn("!cancelled()", job["if"])
        self.assertIn("default_branch", job["if"])

    def test_release_pr_gates_on_tree_comparison(self):
        run = str(load("botvaerk-release-pr.yml")["jobs"]["release-pr"]["steps"])
        self.assertIn("tree.sha", run)
        self.assertNotIn("ahead_by", run)
        self.assertIn("::warning::", run)
        self.assertIn("env.SINCE", run)

    def test_release_pr_body_is_the_release_report(self):
        job = load("botvaerk-release-pr.yml")["jobs"]["release-pr"]
        self.assertEqual(job["permissions"], {"contents": "read", "pull-requests": "write", "actions": "write",
                                              "issues": "read", "checks": "read"})
        checkout = job["steps"][0]
        self.assertIs(checkout["with"]["persist-credentials"], False)
        run = str(job["steps"])
        self.assertIn("botvaerk_release report", run)
        self.assertIn("Release report missing", run)
        self.assertIn("60000", run)


if __name__ == "__main__":
    unittest.main()
