"""Tests of .github/workflows/reusable-hotfix.yml (#380). The file is read (triggers, permissions, pins, gating), and its pick, land and
report scripts are run with bash against a real temp repo or a fake `gh`. Needs PyYAML; the run tests also need bash and jq."""
import json
import os
import re
import shutil
import subprocess
import unittest

try:
    import yaml
except ImportError:  # pragma: no cover  (test_workflows_valid_yaml fails CI when it is missing)
    yaml = None

from .test_hotfix import dependent

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
with open(os.path.join(ROOT, ".github", "workflows", "reusable-hotfix.yml"), encoding="utf-8") as f:
    TEXT = f.read()
WF = yaml.safe_load(TEXT) if yaml else {}
JOBS = WF.get("jobs", {})
TRIGGERS = WF.get("on", WF.get(True, {}))   # YAML 1.1 reads a bare `on` as True
RUNS = yaml is not None and shutil.which("bash") and shutil.which("jq")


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

    def test_the_script_is_the_pinned_toolkit_copy_moved_out_of_the_workspace(self):
        for name in ("plan", "pick"):
            co = [s["with"] for s in JOBS[name]["steps"] if s.get("uses", "").startswith("actions/checkout")]
            self.assertEqual((co[1]["repository"], co[1]["ref"]), ("duroflex/botvaerk", "${{ inputs.toolkit_ref }}"))
            run = run_text(name)
            self.assertLess(run.index('mv .botvaerk-toolkit "$RUNNER_TEMP/toolkit"'), run.index("hotfix.py"))
            for line in re.findall(r"python3[^\n]*", run):
                self.assertRegex(line, r'^python3 -I "(\$script|\$RUNNER_TEMP/toolkit/toolkit/botvaerk_release/hotfix\.py)"')
        for name in ("heavy", "land", "report"):
            self.assertNotRegex(run_text(name), r"python|hotfix\.py")
            self.assertFalse([s for s in JOBS[name]["steps"] if "uses" in s], name)   # no checkout: no branch code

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
        run = run_text("heavy")
        for needle in ("actions/workflows/$WORKFLOW/dispatches", "inputs[$HEAVY_INPUT]=true", "head_sha=$SHA", "created_at >=",
                       '[ "$n" -ge 5 ] && return 1', '"$conclusion" != "success"'):
            self.assertIn(needle, run)
        self.assertNotIn("|| true", run)

    def test_land_only_when_pick_and_every_heavy_check_are_green(self):
        self.assertEqual(JOBS["land"]["if"],
                         "needs.pick.result == 'success' && needs.pick.outputs.result == 'picked' && needs.heavy.result == 'success'")
        self.assertEqual(sorted(JOBS["land"]["needs"]), ["heavy", "pick", "plan"])

    def test_report_runs_after_any_started_plan(self):
        self.assertEqual(JOBS["report"]["if"], "always() && needs.plan.result != 'skipped'")
        self.assertEqual(sorted(JOBS["report"]["needs"]), ["heavy", "land", "pick", "plan"])


FAKE_GH = """#!/bin/bash
# records every call; answers the reads from env; FAIL_MATCH makes a matching call fail
echo "$*" >> "$GH_LOG"
if [ -n "$FAIL_MATCH" ] && [[ "$*" == *"$FAIL_MATCH"* ]]; then exit 1; fi
case "$*" in
  *git/ref/heads/releases/*) echo "$NOW_TARGET" ;;
  *git/ref/heads/release*) echo "$NOW_RELEASE" ;;
  *compare/*) echo "$COMPARE" ;;
  *pulls/*) cat "$PR_DIR/pr-${2##*/}.json" ;;
  *comments*) f="${@: -2:1}"; cat "${f#body=@}" >> "$COMMENTS" ;;
esac
"""


@unittest.skipUnless(RUNS, "needs PyYAML, bash and jq")
class Scripts(unittest.TestCase):
    def setUp(self):
        self.repo = dependent(self)
        self.tmp = os.path.join(self.repo.root, "runner")
        self.bin = os.path.join(self.repo.root, "bin")
        os.mkdir(self.tmp)
        os.mkdir(self.bin)
        with open(os.path.join(self.bin, "gh"), "w", encoding="utf-8") as f:
            f.write(FAKE_GH)
        os.chmod(os.path.join(self.bin, "gh"), 0o755)

    def path(self, name):
        return os.path.join(self.repo.root, name)

    def read(self, name):
        if not os.path.exists(self.path(name)):
            return ""
        with open(self.path(name), encoding="utf-8") as f:
            return f.read()

    def bash(self, job, cwd, **env):
        step = [s for s in JOBS[job]["steps"] if "run" in s][-1]
        base = {**self.repo.env, "PATH": self.bin + os.pathsep + os.environ["PATH"], "RUNNER_TEMP": self.tmp,
                "GITHUB_OUTPUT": self.path("output"), "GITHUB_STEP_SUMMARY": self.path("summary"), "GITHUB_REPOSITORY": "o/r",
                "GITHUB_SERVER_URL": "https://example.invalid", "GH_TOKEN": "x", "GH_LOG": self.path("gh.log"),
                "COMMENTS": self.path("comments"), "FAIL_MATCH": ""}
        p = subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], cwd=cwd, env={**base, **env},
                           capture_output=True, text=True, check=False)
        outputs = dict(line.split("=", 1) for line in self.read("output").splitlines())
        return p.returncode, outputs

    def toolkit_checkout(self):
        shutil.copytree(os.path.join(ROOT, "toolkit", "botvaerk_release"),
                        os.path.join(self.repo.work, ".botvaerk-toolkit", "toolkit", "botvaerk_release"), dirs_exist_ok=True)

    def run_plan(self, prs):
        for number, data in self.repo.prs.items():
            with open(self.path(f"pr-{number}.json"), "w", encoding="utf-8") as f:
                json.dump(data, f)
        self.toolkit_checkout()
        return self.bash("plan", self.repo.work, PRS=prs, HEAVY="a.yml b.yml", HEAVY_INPUT="heavy", PR_DIR=self.repo.root)

    def test_the_plan_step_hands_the_picks_and_the_checks_to_the_next_jobs(self):
        rc, out = self.run_plan("985 993")
        self.assertEqual((rc, out["prs"], out["hotfix"], out["already"]), (0, "985 993", "hotfix/985-993", "false"))
        self.assertEqual([p.split(":")[0] for p in out["picks"].split()], ["985", "993"])
        self.assertEqual(json.loads(out["heavy"]), ["a.yml", "b.yml"])

    def test_the_plan_step_stops_on_an_unmerged_pr_and_names_it(self):
        self.repo.prs[993]["merged"] = False
        rc, out = self.run_plan("985 993")
        self.assertEqual(rc, 1)
        self.assertEqual(out, {"reason": "hotfix: PR #993 is not merged"})

    def test_the_plan_step_refuses_a_bad_list_before_any_api_call(self):
        rc, out = self.run_plan("985,993")
        self.assertEqual(rc, 1)
        self.assertIn("not a PR number", out["reason"])
        self.assertEqual(self.read("gh.log"), "")

    def pick(self, *order):
        _, plan, _ = self.repo.plan(*order)
        work = self.repo.work
        self.repo.git("checkout", "-q", "--detach", plan["tip"], cwd=work)
        self.toolkit_checkout()
        rc, out = self.bash("pick", work, PICKS=plan["picks"], HOTFIX=plan["hotfix"], TARGET=plan["branch"])
        pushed = self.repo.git("for-each-ref", "--format=%(refname:short)", "refs/heads/hotfix/")
        return rc, out, pushed

    def test_two_dependent_prs_are_pushed_as_one_branch(self):
        rc, out, pushed = self.pick(985, 993)
        self.assertEqual((rc, out["result"], pushed), (0, "picked", "hotfix/985-993"))
        self.assertEqual(out["tip"], self.repo.git("rev-parse", pushed))
        self.assertEqual(self.repo.git("show", f"{pushed}:lib.txt"), "helper\nuses helper")

    def test_a_conflict_pushes_nothing_and_names_the_pr(self):
        rc, out, pushed = self.pick(993, 985)
        self.assertEqual((rc, out["result"], out["failed"], pushed), (1, "conflict", "993", ""))
        self.assertNotIn("tip", out)
        self.assertIn("cherry-pick of PR #993 did not apply", self.read("summary"))

    def land(self, **env):
        base = {"HOTFIX": "hotfix/985-993", "TARGET": "releases/2026-12-21", "BASE": "b", "TIP": "t",
                "NOW_TARGET": "b", "NOW_RELEASE": "b", "COMPARE": "ahead"}
        rc, out = self.bash("land", self.repo.root, **{**base, **env})
        calls = [c for c in self.read("gh.log").splitlines() if "-X " in c]
        return rc, out, [" ".join(c.split()[1:3]) + " " + c.split()[3] for c in calls]

    def test_land_moves_the_branch_then_the_pointer_then_deletes(self):
        rc, out, calls = self.land()
        self.assertEqual((rc, out["landed"]), (0, "true"))
        self.assertEqual(calls, ["-X PATCH repos/o/r/git/refs/heads/releases/2026-12-21",
                                 "-X PATCH repos/o/r/git/refs/heads/release",
                                 "-X DELETE repos/o/r/git/refs/heads/hotfix/985-993"])
        for c in self.read("gh.log").splitlines():
            if "PATCH" in c:
                self.assertIn("force=false", c)

    def test_land_holds_and_moves_nothing_when_a_ref_moved_or_the_tip_is_not_ahead(self):
        for env in ({"NOW_TARGET": "z"}, {"NOW_RELEASE": "z"}, {"COMPARE": "diverged"}, {"FAIL_MATCH": "compare/"}):
            with self.subTest(env=env):
                if os.path.exists(self.path("output")):
                    os.unlink(self.path("output"))
                rc, out, calls = self.land(**env)
                self.assertEqual((rc, out["landed"], calls), (1, "false", []))

    def test_a_failed_pointer_move_keeps_the_hotfix_branch(self):
        rc, out, calls = self.land(FAIL_MATCH="refs/heads/release ")
        self.assertEqual((rc, out["landed"]), (1, "false"))
        self.assertIn("is ahead of release", out["reason"])
        self.assertFalse([c for c in calls if "DELETE" in c])

    def report(self, **env):
        base = {"PRS": "985 993", "PLAN_RESULT": "success", "PLAN_REASON": "", "ALREADY": "false", "PLAN_SKIPPED": "",
                "TARGET": "releases/2026-12-21", "HOTFIX": "hotfix/985-993", "PICK_RESULT": "success", "PICK_OUT": "picked",
                "PICK_SKIPPED": "", "FAILED": "", "HEAVY_RESULT": "success", "LANDED": "true", "REASON": "done", "RUN_URL": "u"}
        rc, _ = self.bash("report", self.repo.root, **{**base, **env})
        self.assertEqual(rc, 0)
        commented = re.findall(r"issues/(\d+)/comments", self.read("gh.log"))
        return commented, self.read("comments")

    def test_every_listed_pr_gets_a_comment(self):
        commented, text = self.report(PLAN_SKIPPED="985")
        self.assertEqual(commented, ["985", "993"])
        self.assertIn("Hotfix for #985 (list: 985 993): already in release: this PR was skipped", text)
        self.assertIn("Hotfix for #993 (list: 985 993): landed: done", text)

    def test_a_stopped_plan_says_why_on_every_pr(self):
        commented, text = self.report(PLAN_RESULT="failure", PLAN_REASON="PR #993 is not merged", PICK_RESULT="skipped")
        self.assertEqual(commented, ["985", "993"])
        self.assertEqual(text.count("stopped before the pick: PR #993 is not merged. Nothing moved"), 2)

    def test_red_heavy_checks_are_not_reported_as_landed(self):
        _, text = self.report(HEAVY_RESULT="failure", LANDED="")
        self.assertIn("nothing was landed", text)
        self.assertNotIn(": landed:", text)

    def test_junk_in_the_list_is_never_expanded_or_quoted(self):
        commented, text = self.report(PRS="985 * @someone", PLAN_RESULT="failure")
        self.assertEqual(commented, ["985"])
        self.assertNotIn("@someone", text)


class Docs(unittest.TestCase):
    def test_the_caller_example_grants_what_the_jobs_need(self):
        with open(os.path.join(ROOT, "toolkit", "docs", "hotfix.md"), encoding="utf-8") as f:
            doc = f.read()
        for needle in ("reusable-hotfix.yml@<commit sha>", "toolkit_ref: <commit sha>", "contents: write", "pull-requests: write",
                       "actions: write", "workflow_dispatch", "types: [closed]", "heavy_workflows:"):
            self.assertIn(needle, doc)


if __name__ == "__main__":
    unittest.main()
