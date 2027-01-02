"""Wiring of Botvaerk's own merge bot caller: trunk mode, protected paths, wake jobs."""
import os
import unittest

from botvaerk_checks import inventory, runner
from botvaerk_merge.pr_rules import split_list
from tests.test_merge_bot import CFG, Fake, decide

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

WF = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".github", "workflows")


def load(name):
    with open(os.path.join(WF, name), encoding="utf-8") as f:
        return yaml.safe_load(f)


@unittest.skipIf(yaml is None, "PyYAML not installed")
class NextFlowSwitch(unittest.TestCase):
    def test_no_workflow_reads_the_old_switch_and_the_release_pr_workflow_is_gone(self):
        for name in sorted(os.listdir(WF)):
            with open(os.path.join(WF, name), encoding="utf-8") as f:
                self.assertNotIn("NEXT_FLOW", f.read(), name)
        for gone in ("botvaerk-release-pr.yml", "release-pr.yml", "release-release-pr.yml"):
            self.assertFalse(os.path.exists(os.path.join(WF, gone)), gone)

    def test_dispatch_is_default_branch_only(self):
        jobs = load("merge-bot.yml")["jobs"]
        for name in ("queue", "watch"):
            self.assertIn("default_branch", jobs[name]["if"], name)

    def test_caller_is_trunk_mode_with_queue_and_watch_only(self):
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


class NextEraRemoved(unittest.TestCase):
    def test_build_next_mergeable_is_gone_from_engine_inventory_and_merge_gate(self):
        ids = {c.id for c in runner.discover(project_dir="/nonexistent")}
        self.assertNotIn("build.next-mergeable", ids)
        self.assertNotIn("build.next-mergeable", {s["id"] for s in inventory.load()})
        with open(os.path.join(WF, "reusable-merge-gate.yml"), encoding="utf-8") as f:
            self.assertNotIn("next-mergeable", f.read())

    def test_the_next_example_files_are_gone(self):
        examples = os.path.join(WF, "..", "..", "examples", "merge-bot")
        self.assertTrue(os.path.isdir(examples))
        for gone in ("next-bot-caller.yml", "next-wake-job.yml"):
            self.assertFalse(os.path.exists(os.path.join(examples, gone)), gone)


if __name__ == "__main__":
    unittest.main()
