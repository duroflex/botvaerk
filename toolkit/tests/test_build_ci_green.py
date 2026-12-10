import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_ci_green import CiGreen
from botvaerk_checks.context.fixture import FixtureContext


def run(runs):
    return CiGreen().run(FixtureContext({"check_runs": runs}))


def done(id_, name, conclusion, t=None):
    return {"id": id_, "name": name, "status": "completed", "conclusion": conclusion, "started_at": t}


class CiGreenTest(unittest.TestCase):
    def test_pass_empty_and_green(self):
        self.assertEqual(run([]).status, Status.PASS)
        self.assertEqual(run([done(1, "unit", "success")]).status, Status.PASS)

    def test_fail_failed_run_ignoring_own_checks(self):
        r = run([{"name": "unit", "conclusion": "failure"}, {"name": "stage-gates", "conclusion": "failure"},
                 {"name": "toolkit pr", "conclusion": "failure"}, {"name": "Stage Gates", "conclusion": "failure"}])
        self.assertEqual(r.status, Status.FAIL)
        self.assertEqual(len(r.findings), 1)

    def test_pass_only_ignored_runs_failed(self):
        self.assertEqual(run([{"name": "toolkit pr / checks", "conclusion": "failure"}]).status, Status.PASS)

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
