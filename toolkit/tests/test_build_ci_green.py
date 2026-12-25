import unittest
from unittest import mock

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_ci_green import CiGreen
from botvaerk_checks.context.fixture import FixtureContext
from botvaerk_checks.context.github import GhError, GitHubContext


def run(runs, wf=()):
    return CiGreen().run(FixtureContext({"check_runs": runs, "workflow_runs": list(wf)}))


def done(id_, name, conclusion, t=None):
    return {"id": id_, "name": name, "status": "completed", "conclusion": conclusion, "started_at": t}


class CiGreenTest(unittest.TestCase):
    def test_pass_green(self):
        self.assertEqual(run([done(1, "unit", "success")]).status, Status.PASS)

    def test_fail_failed_run_ignoring_own_checks(self):
        r = run([{"name": "unit", "conclusion": "failure"}, {"name": "stage-gates", "conclusion": "failure"},
                 {"name": "toolkit pr", "conclusion": "failure"}, {"name": "Stage Gates", "conclusion": "failure"}])
        self.assertEqual(r.status, Status.FAIL)
        self.assertEqual(len(r.findings), 1)

    def test_pass_only_ignored_runs_failed(self):
        self.assertEqual(run([{"name": "toolkit pr", "conclusion": "failure"}]).status, Status.PASS)

    def test_own_check_matched_by_exact_name_only(self):
        self.assertEqual(run([{"name": "toolkit pr / checks", "conclusion": "failure"}]).status, Status.FAIL)
        self.assertEqual(run([{"name": "my stage-gates helper", "conclusion": "failure"}]).status, Status.FAIL)

    def test_latest_run_per_name_wins(self):
        a = done(1, "branch policy", "failure", "2026-01-01T13:38:28Z")
        b = done(2, "branch policy", "success", "2026-01-01T13:39:09Z")
        self.assertEqual(run([a, b]).status, Status.PASS)
        self.assertEqual(run([b, a]).status, Status.PASS)
        x = done(1, "x", "success", "2026-01-01T10:00:00Z")
        y = done(2, "x", "failure", "2026-01-01T11:00:00Z")
        self.assertEqual(run([x, y]).status, Status.FAIL)

    def test_latest_by_id_when_no_times(self):
        self.assertEqual(run([{"id": 9, "name": "x", "conclusion": "success"},
                              {"id": 3, "name": "x", "conclusion": "failure"}]).status, Status.PASS)

    def test_pending_is_not_passing(self):
        r = run([{"id": 1, "name": "unit", "status": "in_progress", "conclusion": None, "started_at": "2026-01-01T10:00:00Z"}])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("not finished", r.findings[0])
        self.assertEqual(run([{"id": 1, "name": "stage-gates", "status": "in_progress", "conclusion": None}]).status, Status.PASS)
        newer = [done(1, "u", "success", "2026-01-01T10:00:00Z"),
                 {"id": 2, "name": "u", "status": "queued", "conclusion": None, "started_at": "2026-01-01T11:00:00Z"}]
        self.assertEqual(run(newer).status, Status.FAIL)


def wfrun(id_, wf, suite, status="completed", attempt=1):
    return {"id": id_, "workflow_id": wf, "path": f".github/workflows/w{wf}.yml", "name": f"w{wf}",
            "check_suite_id": suite, "run_attempt": attempt, "status": status, "conclusion": None}


def cr(id_, name, conclusion, suite, t=None, status="completed"):
    return {"id": id_, "name": name, "status": status, "conclusion": conclusion, "started_at": t,
            "check_suite": {"id": suite}}


class CiGreenWorkflowTest(unittest.TestCase):
    def test_same_name_in_different_workflows_judged_separately(self):
        runs = [cr(1, "check", "failure", 10), cr(2, "check", "success", 20)]
        wf = [wfrun(100, 1, 10), wfrun(200, 2, 20)]
        r = run(runs, wf)
        self.assertEqual(r.status, Status.FAIL)
        self.assertEqual(len(r.findings), 1)

    def test_rerun_in_same_workflow_supersedes(self):
        runs = [cr(1, "check", "failure", 10, "2026-01-01T10:00:00Z"), cr(2, "check", "success", 10, "2026-01-01T11:00:00Z")]
        self.assertEqual(run(runs, [wfrun(100, 1, 10)]).status, Status.PASS)

    def test_older_workflow_run_superseded_by_newer_run(self):
        runs = [cr(1, "check", "failure", 10), cr(2, "check", "success", 11)]
        wf = [wfrun(100, 1, 10), wfrun(101, 1, 11)]
        self.assertEqual(run(runs, wf).status, Status.PASS)

    def test_newest_workflow_run_without_check_runs_is_pending(self):
        runs = [cr(1, "check", "failure", 10)]
        wf = [wfrun(100, 1, 10), wfrun(101, 1, 11, status="queued")]
        r = run(runs, wf)
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("not finished", r.findings[0])

    def test_run_found_by_details_url(self):
        c = {"id": 1, "name": "check", "status": "completed", "conclusion": "failure",
             "details_url": "https://github.com/o/r/actions/runs/100/job/5"}
        old = wfrun(100, 1, 10)
        new = wfrun(101, 1, 11)
        d = {"id": 2, "name": "check", "status": "completed", "conclusion": "success", "check_suite": {"id": 11}}
        self.assertEqual(run([c, d], [old, new]).status, Status.PASS)


def ended(id_, wf, suite, conclusion, **extra):
    return dict(wfrun(id_, wf, suite), conclusion=conclusion, **extra)


class CiGreenRunStatesTest(unittest.TestCase):
    def test_stale_and_startup_failure_check_runs_fail(self):
        for conclusion in ("stale", "startup_failure"):
            r = run([done(1, "unit", conclusion)])
            self.assertEqual(r.status, Status.FAIL, conclusion)
            self.assertIn("unit", r.findings[0])

    def assert_unreported(self, conclusion, checks):
        """Judged once, and again after waiting for the run to end: the same single finding."""
        green = cr(9, "other", "success", 20)
        other = ended(200, 2, 20, "success")
        over = ([green] + checks, [ended(100, 1, 10, conclusion), other])
        running = ([green, cr(1, "check", None, 10, status="in_progress")], [wfrun(100, 1, 10, status="in_progress"), other])
        for minutes, seq in ((0, [over]), (5, [running, over])):
            ctx, t = Polls(seq, {"wait_minutes": minutes}), [0]
            r = CiGreen(clock=lambda: t[0], sleep=lambda s: t.__setitem__(0, t[0] + s)).run(ctx)
            self.assertEqual((r.status, len(r.findings), ctx.fetches), (Status.FAIL, 1, len(seq) - 1), r.findings)
            self.assertIn(f"ended {conclusion} on the head commit without a failed check run: w1", r.findings[0])

    def test_failure_run_without_a_failed_check_run(self):
        self.assert_unreported("failure", [])

    def test_timed_out_run_without_a_failed_check_run(self):
        self.assert_unreported("timed_out", [])

    def test_action_required_run_without_a_failed_check_run(self):
        self.assert_unreported("action_required", [])

    def test_cancelled_run_without_a_failed_check_run(self):
        self.assert_unreported("cancelled", [])

    def test_stale_run_without_a_failed_check_run(self):
        self.assert_unreported("stale", [])

    def test_startup_failure_run_without_a_failed_check_run(self):
        self.assert_unreported("startup_failure", [])

    def test_failed_run_showing_only_green_jobs_fails(self):
        for conclusion in ("failure", "cancelled"):
            self.assert_unreported(conclusion, [cr(2, "check", "success", 10)])

    def test_failed_ignored_or_own_job_explains_its_failed_run(self):
        for name, ignore in (("stage-gates", []), ("advisory", ["advisory"])):
            ctx = FixtureContext({"check_runs": [cr(1, "build", "success", 10), cr(2, name, "failure", 10)],
                                  "workflow_runs": [ended(100, 1, 10, "failure")],
                                  "config": {"params": {"build.ci-green": {"ignore": ignore}}}})
            self.assertEqual(CiGreen().run(ctx).status, Status.PASS, name)

    def test_superseded_run_without_check_runs_passes(self):
        runs = [cr(1, "check", "success", 11)]
        self.assertEqual(run(runs, [ended(100, 1, 10, "cancelled"), ended(101, 1, 11, "success")]).status, Status.PASS)

    def test_cancelled_same_second_twin_is_judged_on_the_other(self):
        at = {"event": "pull_request", "head_sha": "abc", "created_at": "2026-01-01T10:00:00Z"}
        wf = [ended(100, 1, 10, "success", **at), ended(101, 1, 11, "cancelled", **at)]
        self.assertEqual(run([cr(1, "check", "success", 10)], wf).status, Status.PASS)
        r = run([cr(1, "check", "failure", 10)], wf)
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("failed on the head commit: check", r.findings[0])

    def test_running_workflow_with_all_shown_jobs_done_is_unfinished(self):
        # a job with `needs:` has no check run until the jobs before it are done; the job may share the workflow's name
        for name in ("build", "w1"):
            r = run([cr(1, name, "success", 10)], [wfrun(100, 1, 10, status="in_progress")])
            self.assertEqual(r.status, Status.FAIL, name)
            self.assertIn("not finished", r.findings[0])

    def test_own_running_job_explains_its_running_workflow(self):
        for name, ignore in (("stage-gates", []), ("repo checks", ["repo checks"])):
            runs = [cr(1, "build", "success", 10), cr(2, name, None, 10, status="in_progress")]
            ctx = FixtureContext({"check_runs": runs, "workflow_runs": [wfrun(100, 1, 10, status="in_progress")],
                                  "config": {"params": {"build.ci-green": {"ignore": ignore}}}})
            self.assertEqual(CiGreen().run(ctx).status, Status.PASS, name)


def scr(name, status="completed", conclusion="success"):
    return {"name": name, "status": status, "conclusion": conclusion}


class CiGreenSimpleTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run([scr("a"), scr("b", conclusion="neutral"), scr("c", conclusion="skipped")]).status, Status.PASS)

    def test_fail_failure(self):
        r = run([scr("a"), scr("lint", conclusion="failure")])
        self.assertEqual(r.status, Status.FAIL)
        self.assertEqual(len(r.findings), 1)
        self.assertIn("lint", r.findings[0])

    def test_fail_in_progress(self):
        r = run([scr("slow", status="in_progress", conclusion=None)])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("slow", r.findings[0])

    def test_no_runs_passes_not_skip(self):
        # the ci gate never skips
        self.assertEqual(run([]).status, Status.PASS)


class IgnoreTest(unittest.TestCase):
    def run_ignore(self, runs, ignore):
        cfg = {"params": {"build.ci-green": {"ignore": ignore}}}
        return CiGreen().run(FixtureContext({"check_runs": runs, "config": cfg}))

    def test_ignored_running_self_job_passes(self):
        r = self.run_ignore([scr("a"), scr("repo checks", status="in_progress", conclusion=None)], ["repo checks"])
        self.assertEqual(r.status, Status.PASS)

    def test_non_ignored_running_reports_still_running(self):
        r = self.run_ignore([scr("a"), scr("slow", status="queued", conclusion=None)], ["repo checks"])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("not finished", r.findings[0])

    def test_default_ignores_nothing(self):
        r = run([scr("repo checks", status="in_progress", conclusion=None)])
        self.assertEqual(r.status, Status.FAIL)


class Polls(FixtureContext):
    """Each refresh_runs moves to the next (check_runs, workflow_runs) snapshot; the last one repeats. An exception is raised."""

    def __init__(self, snapshots, params):
        super().__init__({"config": {"params": {"build.ci-green": params}}})
        self.snapshots, self.fetches = list(snapshots), 0
        self._take()

    def _take(self):
        snap = self.snapshots.pop(0) if len(self.snapshots) > 1 else self.snapshots[0]
        if isinstance(snap, Exception):
            raise snap
        self.check_runs, self.workflow_runs = snap if isinstance(snap, tuple) else (snap, [])

    def refresh_runs(self):
        self.fetches += 1
        self._take()


class WaitTest(unittest.TestCase):
    queued = [scr("a"), scr("slow", status="queued", conclusion=None)]

    def wait(self, snapshots, wait_minutes=5, **params):
        now, self.slept = [0.0], []

        def sleep(seconds):
            self.slept.append(seconds)
            now[0] += seconds

        if wait_minutes is not None:
            params["wait_minutes"] = wait_minutes
        self.ctx = Polls(snapshots, params)
        with mock.patch("sys.stderr"):
            return CiGreen(clock=lambda: now[0], sleep=sleep).run(self.ctx)

    def test_queued_siblings_then_success_passes(self):
        r = self.wait([self.queued, self.queued, [scr("a"), scr("slow")]])
        self.assertEqual(r.status, Status.PASS)
        self.assertEqual(self.slept, [30, 30])

    def test_late_failure_fails_at_once(self):
        two = self.queued + [scr("b", status="queued", conclusion=None)]
        late = [scr("slow", conclusion="failure"), scr("b", status="queued", conclusion=None)]
        r = self.wait([two, late])
        self.assertEqual(r.status, Status.FAIL)
        self.assertEqual(self.ctx.fetches, 1)
        self.assertIn("failed on the head commit: slow", " ".join(r.findings))

    def test_already_failed_does_not_wait(self):
        r = self.wait([self.queued + [scr("lint", conclusion="failure")]])
        self.assertEqual((r.status, self.slept), (Status.FAIL, []))

    def test_timeout_fails_and_says_it_waits(self):
        r = self.wait([self.queued], wait_minutes=1.2)
        self.assertEqual(r.status, Status.FAIL)
        self.assertEqual(self.slept, [30, 30, 12])
        self.assertIn("still waiting", r.findings[0])
        self.assertIn("slow", r.findings[1])

    def test_refetch_error_fails(self):
        r = self.wait([self.queued, GhError("boom")])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("boom", r.findings[0])

    def test_default_and_zero_judge_once(self):
        for minutes in (None, 0):
            r = self.wait([self.queued, [scr("slow")]], wait_minutes=minutes)
            self.assertEqual((r.status, self.slept, self.ctx.fetches), (Status.FAIL, [], 0))

    def test_bad_wait_minutes_is_a_config_error(self):
        for bad in ("5", True, -1):
            r = self.wait([[scr("a")]], wait_minutes=bad)
            self.assertEqual(r.status, Status.FAIL)
            self.assertIn("wait_minutes", r.findings[0])

    def test_workflow_that_ends_without_check_runs_fails(self):
        queued = ([], [wfrun(100, 1, 10, status="queued")])
        for conclusion in ("cancelled", "startup_failure"):
            ended = ([], [dict(wfrun(100, 1, 10), conclusion=conclusion)])
            self.assertEqual(self.wait([queued, ended]).status, Status.FAIL, conclusion)
        ok = ([], [dict(wfrun(100, 1, 10), conclusion="success")])
        self.assertEqual(self.wait([queued, ok]).status, Status.PASS)

    def test_later_job_of_a_running_workflow_is_judged(self):
        running = [wfrun(100, 1, 10, status="in_progress")]
        first = cr(1, "build", "success", 10)
        later = ([first, cr(2, "deploy", "failure", 10)], [wfrun(100, 1, 10)])
        r = self.wait([([first], running), later])
        self.assertEqual((r.status, self.slept), (Status.FAIL, [30]))
        self.assertIn("deploy", " ".join(r.findings))

    def test_ignored_unfinished_gate_is_not_waited_for_through_its_workflow(self):
        other = dict(cr(1, "other gate", None, 10), status="in_progress")
        r = self.wait([([other], [wfrun(100, 1, 10, status="in_progress")])], ignore=["other gate"])
        self.assertEqual((r.status, self.slept), (Status.PASS, []))


class GithubRefreshTest(unittest.TestCase):
    def test_refresh_runs_asks_github_again(self):
        calls = []

        def gh(path):
            calls.append(path)
            return {"head": {"sha": "abc"}} if "/pulls/" in path else {"check_runs": [], "workflow_runs": []}

        ctx = GitHubContext("o/r", 1, gh=gh)
        for _ in range(2):
            ctx.check_runs, ctx.workflow_runs, ctx.check_runs
        self.assertEqual(len(calls), 3)
        ctx.refresh_runs()
        ctx.check_runs, ctx.workflow_runs
        self.assertEqual(len(calls), 5)
