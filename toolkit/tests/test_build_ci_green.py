import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_ci_green import CiGreen
from botvaerk_checks.context.fixture import FixtureContext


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
        # parity with stage_gates.py: the ci gate never skips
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
