"""Every job of Botvaerk's own next flow stays off until the repo variable NEXT_FLOW is 'on' (#219)."""
import os
import unittest

from botvaerk_merge_bot import split_list
from tests.test_merge_bot import CFG, Fake, decide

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
        jobs = load("merge-bot.yml")["jobs"]
        self.assertTrue(jobs)
        for name, job in jobs.items():
            self.assertIn(SWITCH, str(job.get("if", "")), f"merge-bot.yml job {name}")

    def test_wake_next_jobs_check_the_switch(self):
        for wf in ("pr-checks.yml", "pr-changelog-fragments.yml", "security-secret-scan.yml"):
            job = load(wf)["jobs"].get("wake-next")
            self.assertIsNotNone(job, f"{wf} has no wake-next job")
            self.assertIn(SWITCH, str(job.get("if", "")), f"{wf} wake-next")

    def test_dispatch_is_default_branch_only(self):
        jobs = load("merge-bot.yml")["jobs"]
        for name in ("queue", "watch"):
            self.assertIn("default_branch", jobs[name]["if"], name)

    def test_caller_is_trunk_mode_without_sync_or_release_pr(self):
        wf = load("merge-bot.yml")
        self.assertEqual(set(wf["jobs"]), {"queue", "watch"})
        on = wf.get("on", wf.get(True))
        self.assertNotIn("push", on)
        for name, job in wf["jobs"].items():
            self.assertEqual(job["with"]["base"], "main", name)
            self.assertEqual(job["with"]["trunk"], "true", name)
            self.assertEqual(job["with"]["push_environment"], "merge-bot", name)
            self.assertEqual(set(job["secrets"]), {"push_app_id", "push_app_private_key"}, name)
            self.assertEqual(job["with"]["bot_login"], "botvaerk-merge[bot]", name)
        self.assertIn("branch policy", wf["jobs"]["queue"]["with"]["pr_checks"].splitlines())
        self.assertFalse(os.path.exists(os.path.join(WF, "botvaerk-release-pr.yml")))

    def test_queue_lands_protected_paths_only_with_the_environment_guard(self):
        jobs = load("merge-bot.yml")["jobs"]
        self.assertEqual(jobs["queue"]["with"]["land_protected"], "true")
        self.assertEqual(split_list(jobs["queue"]["with"]["protected_required_checks"]), ["merge-bot-env-only"])
        self.assertNotIn("land_protected", jobs["watch"]["with"])
        self.assertEqual(load("pr-checks.yml")["jobs"]["merge-bot-env-only"]["name"], "merge-bot-env-only")

    def test_bot_refuses_prs_on_the_repos_protected_paths(self):
        self.assertNotIn("protected_paths", load("merge-bot.yml")["jobs"]["queue"]["with"])   # one source: config.json
        with open(os.path.join(WF, "..", "..", ".botvaerk", "config.json"), encoding="utf-8") as f:
            text = f.read()

        def on_main(**kw):
            fake = Fake(**kw)
            fake.texts[(".botvaerk/config.json", "main")] = text
            return fake
        for f in ("plugins/botvaerk-guard/hooks/git_guard.py", "plugins/botvaerk-guard/hooks/hooks.json",
                  "plugins/botvaerk-guard/.claude-plugin/plugin.json", "plugins/botvaerk/.claude-plugin/plugin.json",
                  ".claude-plugin/marketplace.json", "scripts/check_versions.py", "scripts/check_new.py",
                  ".github/workflows/x.yml", "toolkit/x.py"):
            self.assertEqual(decide(on_main(files=[{"filename": f}]), CFG)[0], "refuse", f)
        self.assertEqual(decide(on_main(files=[{"filename": "scripts/flow_report.py"}]), CFG)[0], "merge")

    def test_wake_next_jobs_follow_main(self):
        for name in ("pr-checks.yml", "pr-changelog-fragments.yml", "security-secret-scan.yml"):
            cond = load(name)["jobs"]["wake-next"]["if"]
            self.assertIn("github.ref_name == 'main'", cond, name)
            self.assertIn("'main-test/'", cond, name)


if __name__ == "__main__":
    unittest.main()
