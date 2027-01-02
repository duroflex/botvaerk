"""Tests of .github/workflows/reusable-hotfix.yml (#380): triggers, permissions, pins, gating and that the jobs only call
hotfix_ci.py (whose behaviour test_hotfix_ci.py tests). Needs PyYAML."""
import contextlib
import io
import os
import re
import shutil
import subprocess
import unittest
from unittest import mock

try:
    import yaml
except ImportError:  # pragma: no cover  (test_workflows_valid_yaml fails CI when it is missing)
    yaml = None

from botvaerk_release import hotfix_ci

from .test_hotfix import dependent

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
with open(os.path.join(ROOT, ".github", "workflows", "reusable-hotfix.yml"), encoding="utf-8") as f:
    TEXT = f.read()
WF = yaml.safe_load(TEXT) if yaml else {}
JOBS = WF.get("jobs", {})
TRIGGERS = WF.get("on", WF.get(True, {}))   # YAML 1.1 reads a bare `on` as True


def code(text):
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def run_text(job):
    return "\n".join(s["run"] for s in JOBS[job].get("steps", []) if "run" in s)


@unittest.skipIf(yaml is None, "PyYAML not installed")
class Shape(unittest.TestCase):
    def test_only_workflow_call_with_the_project_specifics_as_inputs(self):
        self.assertEqual(list(TRIGGERS), ["workflow_call"])
        inputs = TRIGGERS["workflow_call"]["inputs"]
        self.assertEqual(sorted(n for n, i in inputs.items() if i["required"]), ["heavy_workflows", "prs", "toolkit_ref"])
        self.assertEqual({n: i["default"] for n, i in inputs.items() if not i["required"]},
                         {"heavy_input": "heavy", "label": "hotfix", "python_version": "3.13", "runs_on": "ubuntu-latest"})
        for name, job in JOBS.items():
            self.assertEqual(job["runs-on"], "${{ inputs.runs_on }}", name)

    def test_plan_runs_only_for_merged_labelled_prs_or_dispatch(self):
        cond = JOBS["plan"]["if"]
        self.assertIn("github.event_name == 'workflow_dispatch'", cond)
        self.assertIn("github.event_name == 'pull_request' && github.event.pull_request.merged == true", cond)
        self.assertIn("contains(github.event.pull_request.labels.*.name, inputs.label)", cond)

    def test_concurrency_never_cancels_and_skipped_runs_do_not_queue(self):
        c = WF["concurrency"]
        self.assertIn("format('hotfix-{0}', inputs.prs)", c["group"])
        self.assertIn("github.run_id", c["group"])
        self.assertIs(c["cancel-in-progress"], False)

    def test_least_privilege_per_job(self):
        self.assertEqual(WF["permissions"], {})
        self.assertEqual({n: j["permissions"] for n, j in JOBS.items()}, {
            "plan": {"contents": "read", "pull-requests": "read"}, "pick": {"contents": "write"},
            "heavy": {"contents": "read", "actions": "write"}, "land": {"contents": "write"},
            "report": {"pull-requests": "write"}})

    def test_dispatch_on_main_only_and_a_full_toolkit_sha_before_any_checkout(self):
        first = JOBS["plan"]["steps"][0]["run"]
        self.assertIn('"refs/heads/main"', first)
        self.assertIn("[0-9a-f]{40}", first)

    def test_actions_are_pinned_and_checkouts_keep_no_token(self):
        for job in JOBS.values():
            for s in job["steps"]:
                if "uses" in s:
                    self.assertRegex(s["uses"], r"@[0-9a-f]{40}$")
                    if s["uses"].startswith("actions/checkout"):
                        self.assertIs(s["with"]["persist-credentials"], False)

    def test_no_expression_in_a_run_script_and_no_pr_text(self):
        for name, job in JOBS.items():
            for s in job["steps"]:
                self.assertNotIn("${{", s.get("run", ""), name)
        for bad in ("pull_request.title", "pull_request.body", "head.ref", "head_ref", "head.label", "event.comment",
                    "pull_request_target", "continue-on-error"):
            self.assertNotIn(bad, code(TEXT))
        self.assertEqual(set(re.findall(r"secrets\.(\w+)", TEXT)), set())

    def test_the_script_is_the_pinned_toolkit_copy(self):
        for name, job in JOBS.items():
            [co] = [s["with"] for s in job["steps"] if s.get("with", {}).get("repository")]
            ref = "${{ job.workflow_sha }}" if name == "report" else "${{ inputs.toolkit_ref }}"
            self.assertEqual((co["repository"], co["ref"]), ("duroflex/botvaerk", ref), name)
            calls = re.findall(r"python3[^\n]*", run_text(name))
            self.assertEqual(len(calls), 1, name)
            self.assertRegex(calls[0], rf'^python3 -I "?(\$RUNNER_TEMP/toolkit|\.botvaerk-toolkit)/toolkit/botvaerk_release/hotfix_ci\.py"? {name}$')

    def test_the_toolkit_is_moved_out_of_the_workspace_that_holds_caller_code(self):
        for name in ("plan", "pick"):
            run = run_text(name)
            self.assertLess(run.index('mv .botvaerk-toolkit "$RUNNER_TEMP/toolkit"'), run.index("hotfix_ci.py"))
        for name in ("heavy", "land", "report"):   # no checkout of the caller: no branch code
            self.assertEqual([s["with"]["repository"] for s in JOBS[name]["steps"] if s.get("uses", "").startswith("actions/checkout")],
                             ["duroflex/botvaerk"], name)

    def test_the_report_needs_no_valid_toolkit_ref_and_runs_only_the_workflow_commit(self):
        first = JOBS["report"]["steps"][0]
        self.assertEqual(first["env"], {"WORKFLOW_SHA": "${{ job.workflow_sha }}"})
        self.assertIn("[0-9a-f]{40}", first["run"])
        self.assertNotIn("toolkit_ref", str(JOBS["report"]))

    def test_checkouts_of_the_caller(self):
        first = {n: [s["with"] for s in JOBS[n]["steps"] if s.get("uses", "").startswith("actions/checkout")][0]
                 for n in ("plan", "pick")}
        self.assertEqual(first["plan"]["ref"], "main")
        self.assertEqual(first["pick"]["ref"], "${{ needs.plan.outputs.tip }}")

    def test_one_push_of_one_branch_never_forced(self):
        pushes = re.findall(r"git [^\n]*push [^\n]*", code(TEXT))
        self.assertEqual(len(pushes), 1)
        self.assertIn("HEAD:refs/heads/$HOTFIX", pushes[0])
        self.assertNotRegex(code(TEXT), r"force=true|--force|force-with-lease|-f force|\+refs/|push [^\n]*\+")

    def test_heavy_runs_once_per_workflow_of_the_input_after_a_pick(self):
        heavy = JOBS["heavy"]
        self.assertEqual(heavy["strategy"], {"fail-fast": False, "matrix": {"workflow": "${{ fromJSON(needs.plan.outputs.heavy) }}"}})
        self.assertEqual(heavy["if"], "needs.pick.result == 'success' && needs.pick.outputs.result == 'picked'")

    def test_the_push_follows_only_a_pick(self):
        push = JOBS["pick"]["steps"][-1]
        self.assertEqual(push["if"], "steps.pick.outputs.result == 'picked'")
        self.assertIn("git ", push["run"])

    def test_land_only_when_pick_and_every_heavy_check_are_green(self):
        self.assertEqual(JOBS["land"]["if"],
                         "needs.pick.result == 'success' && needs.pick.outputs.result == 'picked' && needs.heavy.result == 'success'")
        self.assertEqual(sorted(JOBS["land"]["needs"]), ["heavy", "pick", "plan"])

    def test_report_runs_after_any_started_plan(self):
        self.assertEqual(JOBS["report"]["if"], "always() && needs.plan.result != 'skipped'")
        self.assertEqual(sorted(JOBS["report"]["needs"]), ["heavy", "land", "pick", "plan"])


@unittest.skipIf(yaml is None or not shutil.which("bash"), "needs PyYAML and bash")
class Push(unittest.TestCase):
    """The push step, run with bash after a real pick, against a bare repository."""

    def setUp(self):
        self.repo = dependent(self)
        self.bare = os.path.join(self.repo.root, "origin.git")
        self.repo.git("clone", "-q", "--bare", self.repo.src, self.bare, cwd=self.repo.root)
        self.repo.git("remote", "set-url", "origin", self.bare, cwd=self.repo.work)
        _, plan, _ = self.repo.plan(985, 993)
        self.repo.git("checkout", "-q", "--detach", plan["tip"], cwd=self.repo.work)
        env = {"PICKS": plan["picks"], "HOTFIX": plan["hotfix"], "TARGET": plan["branch"]}
        with mock.patch.dict(os.environ, {"GITHUB_OUTPUT": os.devnull, "GITHUB_STEP_SUMMARY": os.devnull}), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(hotfix_ci.main(["pick"], env=env, runner=self.repo.runner), 0)
        self.tip = self.repo.git("rev-parse", "HEAD", cwd=self.repo.work)

    def push(self):
        env = {**self.repo.env, "GH_TOKEN": "x", "HOTFIX": "hotfix/985-993", "TARGET": "releases/2026-12-21", "TIP": self.tip,
               "GITHUB_SERVER_URL": "https://example.invalid", "GITHUB_STEP_SUMMARY": os.path.join(self.repo.root, "summary")}
        return subprocess.run(["bash", "-eo", "pipefail", "-c", JOBS["pick"]["steps"][-1]["run"]], cwd=self.repo.work, env=env,
                              capture_output=True, text=True, check=False).returncode

    def remote(self):
        return self.repo.git("rev-parse", "refs/heads/hotfix/985-993", cwd=self.bare)

    def test_the_branch_is_pushed_to_the_origin(self):
        self.assertEqual(self.push(), 0)
        self.assertEqual(self.remote(), self.tip)

    def test_an_existing_branch_is_never_overwritten(self):
        other = self.repo.git("rev-parse", "main", cwd=self.bare)
        self.repo.git("branch", "hotfix/985-993", other, cwd=self.bare)
        self.assertNotEqual(self.push(), 0)
        self.assertEqual(self.remote(), other)
        self.assertFalse(os.path.exists(os.path.join(self.repo.root, "summary")))


class Docs(unittest.TestCase):
    def test_the_caller_example_grants_what_the_jobs_need(self):
        with open(os.path.join(ROOT, "toolkit", "docs", "hotfix.md"), encoding="utf-8") as f:
            doc = f.read()
        for needle in ("reusable-hotfix.yml@<commit sha>", "toolkit_ref: <commit sha>", "contents: write", "pull-requests: write",
                       "actions: write", "workflow_dispatch", "types: [closed]", "heavy_workflows:"):
            self.assertIn(needle, doc)


if __name__ == "__main__":
    unittest.main()
