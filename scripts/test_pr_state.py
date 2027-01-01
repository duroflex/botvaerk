import contextlib
import datetime
import io
import unittest

import pr_state
from botvaerk_forge.fake import FakeForge

NOW = datetime.datetime(2026, 12, 12, 9, 0, 0, tzinfo=datetime.timezone.utc)


def fake(pr, runs):
    return FakeForge(prs={7: pr}, commit_checks={"abc": runs})


def pr(**kw):
    return {"state": "open", "draft": False, "merged_at": None, "mergeable_state": "clean", "head": {"sha": "abc"}, **kw}


def done(conclusion="success", name="build", started="2026-12-12T08:00:00Z", id=1):
    return {"status": "completed", "conclusion": conclusion, "name": name, "started_at": started, "id": id}


class StateLine(unittest.TestCase):
    def line(self, p, runs):
        return pr_state.state_line("o/r", 7, forge=fake(p, runs), now=NOW)

    def test_open_green(self):
        self.assertEqual(self.line(pr(), [done()]),
                         "PR 7 state=open draft=false mergeable=clean checks=green at=2026-12-12T09:00:00Z")

    def test_merged_wins_over_closed(self):
        self.assertIn("state=merged", self.line(pr(state="closed", merged_at="2026-12-12T08:00:00Z"), [done()]))

    def test_closed_and_draft(self):
        out = self.line(pr(state="closed", draft=True), [done()])
        self.assertIn("state=closed draft=true", out)

    def test_checks_red_pending_green(self):
        self.assertIn("checks=red", self.line(pr(), [done(), done("failure", name="lint")]))
        self.assertIn("checks=pending", self.line(pr(), [done(), {"status": "in_progress", "name": "lint"}]))
        self.assertIn("checks=pending", self.line(pr(), []))
        self.assertIn("checks=green", self.line(pr(), [done(), done("skipped", name="lint")]))

    def test_superseded_runs_do_not_count(self):
        runs = [done("failure", started="2026-12-12T08:00:00Z", id=1), done(started="2026-12-12T08:05:00Z", id=2),
                done("failure", name="lint", started="2026-12-12T08:00:00Z", id=3)]
        self.assertIn("checks=red", self.line(pr(), runs))        # lint's newest run still fails
        runs[2] = done("success", name="lint", id=3)
        self.assertIn("checks=green", self.line(pr(), runs))
        self.assertIn("checks=red", self.line(pr(), [done(started="2026-12-12T08:00:00Z", id=1),
                                                     done("failure", started="2026-12-12T08:05:00Z", id=2)]))

    def test_same_start_newest_id_wins(self):
        runs = [done("failure", id=1), done(id=2)]
        self.assertIn("checks=green", self.line(pr(), runs))

    def test_unknown_mergeable(self):
        self.assertIn("mergeable=unknown", self.line(pr(mergeable_state=None), [done()]))


class Fresh(unittest.TestCase):
    def check(self, line):
        return pr_state.is_fresh(line, 300, now=NOW)

    def test_fresh_stale_and_unstamped(self):
        self.assertTrue(self.check("PR 7 state=open at=2026-12-12T08:56:00Z"))
        self.assertFalse(self.check("PR 7 state=open at=2026-12-12T08:54:59Z"))
        self.assertFalse(self.check("PR 7 state=open"))
        self.assertFalse(self.check("PR 7 state=open at=2026-12-12T09:05:00Z"))  # from the future

    def test_cli_check_exit_codes(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(pr_state.main(["--check", "PR 7 at=2020-01-01T00:00:00Z"]), 1)
        self.assertIn("stale", err.getvalue())


if __name__ == "__main__":
    unittest.main()
