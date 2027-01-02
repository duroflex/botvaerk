"""Tests of botvaerk_release/hotfix_ci.py (#533): the jobs of the Hotfix workflow on a real temp repo and FakeForge."""
import contextlib
import io
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

from botvaerk_forge import ForgeError
from botvaerk_forge.fake import FakeForge
from botvaerk_release import hotfix_ci

from .test_hotfix import dependent

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(hotfix_ci.__file__)), "hotfix_ci.py")


class Failing(FakeForge):
    """Fails the calls in `fail` (method name -> how many times, or a branch for move_branch)."""
    fail = {}

    def _maybe(self, name):
        if self.fail.get(name, 0) > 0:
            self.fail[name] -= 1
            raise ForgeError(500, "boom")

    def branch_sha(self, branch):
        self._maybe("branch_sha")
        return super().branch_sha(branch)

    def move_branch(self, branch, sha, force=False):
        if self.fail.get("move") == branch:
            raise ForgeError(422, "not a fast forward")
        super().move_branch(branch, sha, force)

    def file_text(self, path, ref=None):
        self._maybe("file_text")
        return super().file_text(path, ref)

    def compare(self, base, head, counts_only=False):
        self._maybe("compare")
        return super().compare(base, head, counts_only)

    def dispatch_workflow(self, workflow, ref, inputs=None):
        self._maybe("dispatch_workflow")
        super().dispatch_workflow(workflow, ref, inputs)

    def add_comment(self, number, body):
        self._maybe("add_comment")
        return super().add_comment(number, body)


class Case(unittest.TestCase):
    def setUp(self):
        self.repo = dependent(self)
        self.output, self.summary = (os.path.join(self.repo.root, n) for n in ("output", "summary"))
        patch = mock.patch.dict(os.environ, {"GITHUB_OUTPUT": self.output, "GITHUB_STEP_SUMMARY": self.summary})
        patch.start()
        self.addCleanup(patch.stop)

    def read(self, path):
        if not os.path.exists(path):
            return ""
        with open(path, encoding="utf-8") as f:
            return f.read()

    def job(self, name, env, forge=None, **waits):
        if os.path.exists(self.output):
            os.unlink(self.output)
        text = io.StringIO()
        with contextlib.redirect_stdout(text), contextlib.redirect_stderr(text):
            rc = hotfix_ci.main([name], env=env, forge=forge, runner=self.repo.runner, **waits)
        self.log = text.getvalue()
        return rc, dict(line.split("=", 1) for line in self.read(self.output).splitlines())


class PlanAndPick(Case):
    def plan(self, prs="985 993", heavy="a.yml b.yml", heavy_input="heavy", forge=None):
        return self.job("plan", {"PRS": prs, "HEAVY": heavy, "HEAVY_INPUT": heavy_input},
                        forge or FakeForge(prs=self.repo.prs))

    def pick(self, *order):
        _, plan, _ = self.repo.plan(*order)
        self.repo.git("checkout", "-q", "--detach", plan["tip"], cwd=self.repo.work)
        rc, out = self.job("pick", {"PICKS": plan["picks"], "HOTFIX": plan["hotfix"], "TARGET": plan["branch"]})
        return rc, out, plan

    def test_the_plan_hands_the_picks_and_the_checks_to_the_next_jobs(self):
        rc, out = self.plan()
        self.assertEqual((rc, out["prs"], out["hotfix"], out["already"], out["skipped"]), (0, "985 993", "hotfix/985-993", "false", ""))
        self.assertEqual([p.split(":")[0] for p in out["picks"].split()], ["985", "993"])
        self.assertEqual(json.loads(out["heavy"]), ["a.yml", "b.yml"])
        self.assertNotIn("entries", out)
        self.assertIn("## Hotfix plan", self.read(self.summary))

    def test_the_plan_stops_and_says_why(self):
        self.repo.prs[993]["merged"] = False
        self.assertEqual(self.plan(), (1, {"reason": "hotfix: PR #993 is not merged"}))
        self.assertEqual(self.plan(prs="985 7")[1], {"reason": "cannot read PR #7"})
        self.assertIn("no heavy workflow", self.plan(heavy="")[1]["reason"])

    def test_a_bad_list_or_input_name_stops_before_any_api_call(self):
        forge = FakeForge()
        self.assertIn("not a PR number", self.plan(prs="985,993", forge=forge)[1]["reason"])
        self.assertIn("heavy_input", self.plan(heavy_input="a b", forge=forge)[1]["reason"])
        self.assertEqual(forge.reads, [])

    def test_two_dependent_prs_are_picked_onto_the_hotfix_branch(self):
        rc, out, plan = self.pick(985, 993)
        self.assertEqual((rc, out["result"]), (0, "picked"))
        self.assertEqual(out["tip"], self.repo.git("rev-parse", "hotfix/985-993", cwd=self.repo.work))
        self.assertEqual(self.repo.show("lib.txt"), "helper\nuses helper")

    def test_a_conflict_fails_and_names_the_pr(self):
        rc, out, _ = self.pick(993, 985)
        self.assertEqual((rc, out["result"], out["failed"]), (1, "conflict", "993"))
        self.assertNotIn("tip", out)
        self.assertIn("cherry-pick of PR #993 did not apply", self.read(self.summary))

    def test_an_existing_branch_or_a_bad_list_picks_nothing(self):
        env = {"PICKS": "x", "HOTFIX": "hotfix/1", "TARGET": "releases/x"}
        self.assertEqual(self.job("pick", env), (1, {}))
        self.assertEqual(self.job("pick", env), (1, {}))
        self.assertIn("switch -c hotfix/1 failed", self.log)


class Heavy(Case):
    ENV = {"BRANCH": "hotfix/1", "SHA": "s", "WORKFLOW": "a.yml", "HEAVY_INPUT": "heavy", "RUNS_URL": "u"}
    PATH = ".github/workflows/a.yml"

    def heavy(self, conclusion="success", text="      heavy:\n", status="completed", **run):
        mine = {"id": 3, "path": self.PATH, "event": "workflow_dispatch", "head_branch": "hotfix/1",
                "created_at": "9999-01-01T00:00:00Z", "status": status, "conclusion": conclusion, **run}
        self.forge = Failing(texts={(self.PATH, "hotfix/1"): text} if text else {}, runs={"s": [mine]})
        ticks = iter(range(0, 10**6, 600))
        return self.job("heavy", self.ENV, self.forge, sleep=lambda s: None, clock=lambda: next(ticks))[0]

    def test_green_with_the_heavy_input_when_the_workflow_declares_it(self):
        self.assertEqual(self.heavy(), 0)
        self.assertEqual(self.forge.writes, [("dispatch_workflow", "a.yml", "hotfix/1", {"heavy": "true"})])
        self.assertEqual(self.heavy(text="on:\n"), 0)
        self.assertEqual(self.forge.writes, [("dispatch_workflow", "a.yml", "hotfix/1")])

    def test_a_workflow_with_crlf_line_ends_gets_the_heavy_input(self):
        self.assertEqual(self.heavy(text="on:\r\n  inputs:\r\n      heavy:\r\n        type: boolean\r\n"), 0)
        self.assertEqual(self.forge.writes, [("dispatch_workflow", "a.yml", "hotfix/1", {"heavy": "true"})])

    def test_a_missing_workflow_is_tried_five_times(self):
        self.assertEqual(self.heavy(text=None), 1)
        self.assertEqual([r[0] for r in self.forge.reads], ["file_text"] * 5)
        self.assertEqual(self.forge.writes, [])

    def test_a_refused_dispatch_fails(self):
        with mock.patch.object(Failing, "fail", {"dispatch_workflow": 5}):
            self.assertEqual(self.heavy(), 1)
        self.assertEqual(self.forge.writes, [])
        self.assertIn("cannot dispatch a.yml on hotfix/1", self.log)

    def test_anything_but_a_green_run_of_this_dispatch_fails(self):
        for kw in ({"conclusion": "failure"}, {"status": "in_progress"}, {"created_at": "2000-01-01T00:00:00Z"},
                   {"head_branch": "main"}, {"event": "push"}, {"path": ".github/workflows/b.yml"}):
            self.assertEqual(self.heavy(**kw), 1, kw)

    def test_an_unreadable_workflow_dispatches_nothing_and_a_transient_error_is_retried(self):
        self.assertEqual(self.heavy(text=None), 1)
        self.assertEqual(self.forge.writes, [])
        for times, want in ((4, 0), (5, 1)):
            with mock.patch.object(Failing, "fail", {"file_text": times}):
                self.assertEqual(self.heavy(), want, times)


class Land(Case):
    def land(self, target="b", release="b", status="ahead", fail=None):
        env = {"HOTFIX": "hotfix/1", "TARGET": "releases/d", "BASE": "b", "TIP": "t"}
        forge = Failing(branches={"releases/d": target, "release": release}, compares={("b", "t"): {"status": status}})
        with mock.patch.object(Failing, "fail", fail or {}):
            rc, out = self.job("land", env, forge)
        return rc, out, forge.writes

    def test_the_branch_moves_then_the_pointer_then_the_delete(self):
        rc, out, writes = self.land()
        self.assertEqual((rc, out["landed"]), (0, "true"))
        self.assertEqual(writes, [("move_branch", "releases/d", "t", False), ("move_branch", "release", "t", False),
                                  ("delete_branch", "hotfix/1")])

    def test_it_holds_and_moves_nothing(self):
        for kw in ({"target": "z"}, {"release": "z"}, {"status": "diverged"}, {"fail": {"branch_sha": 1}},
                   {"fail": {"compare": 1}}, {"fail": {"move": "releases/d"}}):
            rc, out, writes = self.land(**kw)
            self.assertEqual((rc, out["landed"], writes), (1, "false", []), kw)

    def test_a_failed_pointer_move_keeps_the_hotfix_branch(self):
        rc, out, writes = self.land(fail={"move": "release"})
        self.assertEqual((rc, out["landed"]), (1, "false"))
        self.assertIn("is ahead of release", out["reason"])
        self.assertEqual([w[0] for w in writes], ["move_branch"])


class Report(Case):
    def report(self, fail=None, **env):
        base = {"PRS": "985 993", "PLAN_RESULT": "success", "PLAN_REASON": "", "ALREADY": "false", "PLAN_SKIPPED": "",
                "TARGET": "releases/d", "HOTFIX": "hotfix/985-993", "PICK_RESULT": "success", "PICK_OUT": "picked",
                "PICK_SKIPPED": "", "FAILED": "", "HEAVY_RESULT": "success", "LANDED": "true", "REASON": "done", "RUN_URL": "u"}
        forge = Failing()
        with mock.patch.object(Failing, "fail", fail or {}):
            self.assertEqual(self.job("report", {**base, **env}, forge)[0], 0)
        return [w[1] for w in forge.writes], "".join(w[2] for w in forge.writes)

    def test_every_listed_pr_gets_a_comment(self):
        numbers, text = self.report(PLAN_SKIPPED="985")
        self.assertEqual(numbers, [985, 993])
        self.assertIn("Hotfix for #985 (list: 985 993): already in release: this PR was skipped", text)
        self.assertIn("Hotfix for #993 (list: 985 993): landed: done", text)

    def test_each_ending_is_told(self):
        for env, want in (({"PLAN_RESULT": "failure", "PLAN_REASON": "no"}, "stopped before the pick: no. Nothing moved"),
                          ({"PICK_RESULT": "failure", "FAILED": "993"}, "cherry-pick of #993 onto releases/d did not apply"),
                          ({"HEAVY_RESULT": "failure"}, "nothing was landed"), ({"ALREADY": "true"}, "nothing to do"),
                          ({"LANDED": "false", "REASON": ""}, "held: the release pointer")):
            text = self.report(**env)[1]
            self.assertIn(want, text, env)
            self.assertNotIn(": landed:", text, env)

    def test_junk_in_the_list_is_never_quoted_and_a_refused_comment_only_warns(self):
        numbers, text = self.report(PRS="985 * @someone", PLAN_RESULT="failure")
        self.assertEqual(numbers, [985])
        self.assertNotIn("@someone", text)
        self.assertEqual(self.report(fail={"add_comment": 1})[0], [993])
        self.assertIn("could not comment on #985", self.log)


class ByPath(unittest.TestCase):
    def test_it_runs_isolated_by_file_path(self):
        p = subprocess.run([sys.executable, "-I", SCRIPT, "--help"], capture_output=True, text=True, cwd="/", check=False)
        self.assertEqual(p.returncode, 0, p.stderr)


if __name__ == "__main__":
    unittest.main()
