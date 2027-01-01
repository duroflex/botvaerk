"""Releases go first: which runs are cancelled, which run again, what the merge bot does with a cancelled check, and the
shape of the reusable workflow."""
import json
import os
import re
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO

from botvaerk_merge import pr_rules as bot
import botvaerk_refresh_prs as refresh
from botvaerk_forge import ForgeError
from botvaerk_forge.fake import FakeForge
from botvaerk_release import priority

try:
    import yaml
except ImportError:  # pragma: no cover  (test_workflows_valid_yaml fails CI when it is missing)
    yaml = None

REPO = "o/r"
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
ENV = {"GITHUB_RUN_ID": "900"}


def pr(number=7, sha="abc", ref="feat", labels=(), state="open", repo=REPO):
    return {"number": number, "state": state, "labels": [{"name": n} for n in labels],
            "head": {"sha": sha, "ref": ref, "repo": {"full_name": repo}}}


def run(i=1, **kw):
    r = {"id": i, "workflow_id": 1, "run_number": i, "event": "pull_request", "status": "queued",
         "path": ".github/workflows/checks.yml", "head_branch": "feat", "head_sha": "abc",
         "head_repository": {"full_name": REPO}, "pull_requests": [{"number": 7}], "run_attempt": 1}
    r.update(kw)
    return r


def chosen(runs, prs=None, env=ENV):
    return [r["id"] for r in priority.select(runs, [pr()] if prs is None else prs, priority.load_cfg(env, "main"))]


class Select(unittest.TestCase):
    def test_every_unfinished_status_of_a_pr_check_is_cancelled(self):
        runs = [run(i, status=s) for i, s in enumerate(("queued", "in_progress", "waiting", "requested", "pending"), 1)]
        self.assertEqual(chosen(runs), [1, 2, 3, 4, 5])

    def test_a_finished_run_is_left(self):
        self.assertEqual(chosen([run(status="completed")]), [])

    def test_other_events_are_never_cancelled(self):
        for event in ("push", "schedule", "workflow_dispatch", "workflow_run", "issue_comment", "pull_request_target"):
            self.assertEqual(chosen([run(event=event)]), [], event)

    def test_only_pull_request_can_be_listed(self):
        for event in ("push", "pull_request_target"):
            with self.assertRaisesRegex(ValueError, "events"):
                priority.load_cfg({**ENV, "INPUT_EVENTS": f"pull_request\n{event}"}, "main")

    def test_never_the_merge_bot_workflows(self):
        for name in priority.DEFAULT_PROTECTED:
            self.assertEqual(chosen([run(path=f".github/workflows/{name}")]), [], name)
        called = [{"path": "duroflex/botvaerk/.github/workflows/reusable-merge-bot.yml@abc"}]
        self.assertEqual(chosen([run(path=".github/workflows/own-name.yml", referenced_workflows=called)]), [])

    def test_the_protected_list_is_an_input(self):
        env = {**ENV, "INPUT_PROTECTED_WORKFLOWS": "checks.yml"}
        self.assertEqual(chosen([run()], env=env), [])

    def test_never_the_default_branch_or_a_test_branch(self):
        for branch in ("main", "main-test/7", "", None):
            self.assertEqual(chosen([run(head_branch=branch)], [pr(ref=branch)]), [], branch)
        env = {**ENV, "INPUT_TEST_BRANCH_PREFIX": "queue/"}
        self.assertEqual(chosen([run(head_branch="queue/7")], [pr(ref="queue/7")], env), [])

    def test_never_a_pr_with_the_repair_label(self):
        self.assertEqual(chosen([run()], [pr(labels=["merge:unblock"])]), [])
        env = {**ENV, "INPUT_REPAIR_LABEL": "fix-main"}
        self.assertEqual(chosen([run()], [pr(labels=["fix-main"])], env), [])
        self.assertEqual(chosen([run(head_sha="old")], [pr(labels=["merge:unblock"])]), [])

    def test_never_the_calling_run(self):
        self.assertEqual(chosen([run(900)]), [])

    def test_never_a_run_that_could_not_run_again(self):
        self.assertEqual(chosen([run()], []), [])                        # no open PR
        self.assertEqual(chosen([run(head_sha="old")]), [])              # the PR has moved on
        self.assertEqual(chosen([run(path=None)]), [])                   # unknown workflow

    def test_a_fork_pr_is_matched_by_head_not_by_the_empty_pull_requests(self):
        fork = [pr(repo="f/r")]
        self.assertEqual(chosen([run(pull_requests=[], head_repository={"full_name": "f/r"})], fork), [1])


class Forge(FakeForge):
    def __init__(self, runs, prs=None, refuse=None):
        super().__init__(prs={p["number"]: p for p in ([pr()] if prs is None else prs)}, runs={"abc": runs})
        self.refuse = refuse or {}

    def cancel_run(self, run_id):
        if run_id in self.refuse:
            raise ForgeError(self.refuse[run_id], "no")
        super().cancel_run(run_id)


def quiet(fn, *a, **kw):
    with redirect_stdout(StringIO()):
        return fn(*a, **kw)


class Cancel(unittest.TestCase):
    def test_records_what_was_cancelled_and_not_what_refused(self):
        forge = Forge([run(1), run(2, status="in_progress"), run(3), run(4, event="push")], refuse={2: 409, 3: 502})
        done = quiet(priority.cancel, forge, priority.load_cfg(ENV, "main"))
        self.assertEqual([r["id"] for r in done], [1, 3])   # 502: it may have been cancelled
        self.assertEqual(forge.writes, [("cancel_run", 1)])

    def test_dry_run_cancels_nothing(self):
        forge = Forge([run()])
        self.assertEqual(quiet(priority.cancel, forge, priority.load_cfg(ENV, "main"), True), [])
        self.assertEqual(forge.writes, [])

    def test_main_writes_the_output_resume_reads(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "out")
            self.assertEqual(quiet(priority.main, ["cancel"], {**ENV, "GITHUB_OUTPUT": out}, Forge([run()])), 0)
            with open(out, encoding="utf-8") as f:
                text = f.read().strip().removeprefix("cancelled=")
        self.assertEqual(priority.parse_records(text), [{"id": 1, "attempt": 1, "sha": "abc", "prs": [7]}])

    def test_a_network_error_on_one_cancel_keeps_the_record(self):
        for error in (urllib.error.URLError("down"), TimeoutError("slow"), OSError("reset")):
            class Flaky(Forge):
                def cancel_run(self, run_id):
                    if run_id == 2:
                        raise error
                    super().cancel_run(run_id)
            forge = Flaky([run(1), run(2), run(3)])
            with tempfile.TemporaryDirectory() as tmp:
                out = os.path.join(tmp, "out")
                self.assertEqual(quiet(priority.main, ["cancel"], {**ENV, "GITHUB_OUTPUT": out}, forge), 0)
                with open(out, encoding="utf-8") as f:
                    records = priority.parse_records(f.read().strip().removeprefix("cancelled="))
            self.assertEqual([r["id"] for r in records], [1, 2, 3], error)   # 2 may have been cancelled
            self.assertEqual(forge.writes, [("cancel_run", 1), ("cancel_run", 3)])

    def test_the_record_is_written_when_the_step_is_interrupted(self):
        class Stopped(Forge):
            def cancel_run(self, run_id):
                if run_id == 2:
                    raise KeyboardInterrupt
                super().cancel_run(run_id)
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "out")
            with self.assertRaises(KeyboardInterrupt):
                quiet(priority.main, ["cancel"], {**ENV, "GITHUB_OUTPUT": out}, Stopped([run(1), run(2)]))
            with open(out, encoding="utf-8") as f:
                records = priority.parse_records(f.read().strip().removeprefix("cancelled="))
        self.assertEqual([r["id"] for r in records], [1])

    def test_an_api_failure_does_not_fail_the_release(self):
        class Down(Forge):
            def list_runs(self, status):
                raise ForgeError(500, "down")
        self.assertEqual(quiet(priority.main, ["cancel"], dict(ENV), Down([])), 0)


def record(i=1, attempt=1):
    return {"id": i, "attempt": attempt, "sha": "abc", "prs": [7]}


def ended(i=1, **kw):
    return run(i, **{"status": "completed", "conclusion": "cancelled", **kw})


def again(forge, records):
    failed = quiet(priority.resume, forge, records, sleep=lambda s: None)
    return [w[1] for w in forge.writes if w[0] == "rerun_run"], failed


class Resume(unittest.TestCase):
    def test_exactly_the_recorded_runs_oldest_first(self):
        forge = Forge([ended(2), ended(1), ended(3)])
        self.assertEqual(again(forge, [record(2), record(1)]), ([1, 2], []))

    def test_not_when_the_pr_is_closed_or_has_a_new_head(self):
        for p in (pr(state="closed"), pr(sha="new")):
            self.assertEqual(again(Forge([ended()], [p]), [record()]), ([], []))

    def test_not_when_it_finished_by_itself_or_ran_again(self):
        self.assertEqual(again(Forge([ended(conclusion="success")]), [record()]), ([], []))
        self.assertEqual(again(Forge([ended(run_attempt=2)]), [record()]), ([], []))

    def test_not_when_a_newer_run_of_the_workflow_exists(self):
        forge = Forge([ended(1), ended(2, conclusion="success")])
        self.assertEqual(again(forge, [record(1)]), ([], []))

    def test_waits_for_a_run_that_is_still_ending(self):
        live = run(1, status="in_progress")

        def sleep(_):
            live.update(status="completed", conclusion="cancelled")
        forge = Forge([live])
        self.assertEqual(quiet(priority.resume, forge, [record()], sleep=sleep), [])
        self.assertEqual(forge.writes, [("rerun_run", 1)])

    def test_a_run_that_cannot_start_is_reported_and_the_others_still_run(self):
        class Refuses(Forge):
            def rerun_run(self, run_id):
                if run_id == 1:
                    raise ForgeError(403, "no")
                super().rerun_run(run_id)
        self.assertEqual(again(Refuses([ended(1), ended(2, workflow_id=2)]), [record(1), record(2)]), ([2], [1]))

    def test_a_network_error_on_one_run_does_not_stop_the_others(self):
        class Flaky(Forge):
            def rerun_run(self, run_id):
                if run_id == 1:
                    raise urllib.error.URLError("down")
                super().rerun_run(run_id)
        self.assertEqual(again(Flaky([ended(1), ended(2, workflow_id=2)]), [record(1), record(2)]), ([2], [1]))

    def test_nothing_recorded_is_fine_and_garbage_is_not(self):
        self.assertEqual(priority.parse_records(""), [])
        for bad in ("{}", '[{"id":"1; x","attempt":1,"prs":[]}]', "nope"):
            with self.assertRaises(ValueError):
                priority.parse_records(bad)


NOW = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)


def stamp(minutes):
    return (NOW - timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


class MergeBotOnACancelledCheck(unittest.TestCase):
    def evaluate(self, jobs, conclusion="cancelled", ago=5, other=None):
        head = run(status="completed", conclusion=conclusion, updated_at=stamp(ago))
        runs, by_run = [head], {1: jobs}
        if other:   # a second workflow on the same head
            runs.append(run(2, workflow_id=2, status="completed", conclusion="success"))
            by_run[2] = other
        p = {**pr(labels=[bot.LABEL]), "draft": False, "mergeable": True,
             "base": {"ref": "batch/x", "repo": {"full_name": REPO}}}
        forge = FakeForge(prs={7: p}, files={7: [{"filename": "src/a.py"}]}, repo=REPO, runs={"abc": runs},
                          jobs={i: [{"name": n, "status": "completed" if c else "in_progress", "conclusion": c}
                                    for n, c in js] for i, js in by_run.items()})
        cfg = {"target_branches": ["batch/*"], "required_checks": ["build", "lint"], "sleep": lambda s: None,
               "now": lambda: NOW}
        decision, reasons = bot.evaluate(forge, forge.get_pr(7), cfg)
        if decision == "refuse":
            bot.refuse(forge, forge.get_pr(7), reasons)
        return decision, forge.writes

    def test_cancelled_jobs_wait_and_keep_the_label(self):
        for jobs in ([("build", "cancelled"), ("lint", "cancelled")], [("build", "success"), ("lint", "cancelled")],
                     [("build", "success"), ("lint", "skipped")],
                     [("build", "success"), ("build", "skipped"), ("lint", "success")],
                     [("build", "success"), ("lint", None)], []):   # None = not finished; [] = no job yet
            self.assertEqual(self.evaluate(jobs), ("wait", []), jobs)

    def test_what_succeeded_before_the_cancel_counts(self):
        self.assertEqual(self.evaluate([("build", "success"), ("lint", "success")])[0], "merge")

    def test_a_completed_failed_job_of_a_cancelled_run_stays_a_failure(self):
        for result in ("failure", "timed_out", "action_required", "neutral"):
            decision, writes = self.evaluate([("build", "success"), ("build", result), ("lint", "success")])
            self.assertEqual(decision, "refuse", result)
            self.assertIn(("remove_label", 7, bot.LABEL), writes)

    def test_a_success_in_another_run_does_not_outweigh_that_failure(self):
        decision, _ = self.evaluate([("build", "failure")], other=[("build", "success"), ("lint", "success")])
        self.assertEqual(decision, "refuse")

    def test_a_success_in_another_run_does_not_outweigh_an_unjudged_job(self):
        for result in ("cancelled", "skipped", None):
            got = self.evaluate([("build", result)], other=[("build", "success"), ("lint", "success")])
            self.assertEqual(got, ("wait", []), result)

    def test_a_skipped_job_of_an_old_cancel_is_refused_as_before(self):
        jobs = [("build", "success"), ("build", "skipped"), ("lint", "success")]
        self.assertEqual(self.evaluate(jobs, ago=500)[0], "refuse")

    def test_a_failed_run_is_still_refused(self):
        decision, writes = self.evaluate([("build", "failure"), ("lint", "success")], conclusion="failure")
        self.assertEqual(decision, "refuse")
        self.assertIn(("remove_label", 7, bot.LABEL), writes)

    def test_an_old_cancel_is_refused_as_before(self):
        self.assertEqual(self.evaluate([("build", "cancelled")], ago=bot.CANCELLED_WAIT_MINUTES + 1)[0], "refuse")

    def test_the_refresh_guard_does_not_draft_a_cancelled_pr(self):
        forge = FakeForge(prs={7: {**pr(), "mergeable": True}}, repo=REPO,
                          runs={"abc": [run(status="completed", conclusion="cancelled", updated_at=stamp(5))]})
        cfg = {"qa_gates": [], "ignore_workflows": [], "sleep": lambda s: None}
        self.assertEqual(refresh.guard_one(forge, forge.prs[7], cfg), ("ok", []))
        self.assertEqual(forge.writes, [])


def load(name):
    with open(os.path.join(ROOT, ".github", "workflows", name), encoding="utf-8") as f:
        text = f.read()
    return text, yaml.safe_load(text)


@unittest.skipIf(yaml is None, "PyYAML not installed")
class Shape(unittest.TestCase):
    def test_one_job_with_the_least_rights_and_only_the_workflow_token(self):
        text, wf = load("reusable-release-priority.yml")
        self.assertEqual(wf["permissions"], {})
        self.assertEqual(list(wf["jobs"]), ["priority"])
        self.assertEqual(wf["jobs"]["priority"]["permissions"],
                         {"actions": "write", "contents": "read", "pull-requests": "read"})
        self.assertNotIn("secrets.", text)
        steps = wf["jobs"]["priority"]["steps"]
        self.assertEqual([s["uses"].split("@")[0] for s in steps if "uses" in s], ["actions/checkout"])
        for s in steps:
            self.assertNotIn("${{", s.get("run", ""))
            if "uses" in s:
                self.assertRegex(s["uses"], r"@[0-9a-f]{40}$")

    def test_no_expression_in_any_description(self):
        _, wf = load("reusable-release-priority.yml")
        call = wf.get("on", wf.get(True))["workflow_call"]
        for spec in [*call["inputs"].values(), *call["outputs"].values()]:
            self.assertNotIn("${{", spec["description"])

    def test_the_release_cut_cancels_first_and_always_resumes(self):
        _, wf = load("release-cut.yml")
        jobs = wf["jobs"]
        self.assertEqual(jobs["priority"]["with"]["mode"], "cancel")
        self.assertEqual(jobs["cut"]["needs"], "priority")
        self.assertEqual(jobs["resume"]["needs"], ["priority", "cut"])
        self.assertTrue(re.search(r"always\(\)", jobs["resume"]["if"]))
        self.assertEqual(jobs["resume"]["with"]["cancelled"], "${{ needs.priority.outputs.cancelled }}")


if __name__ == "__main__":
    unittest.main()
