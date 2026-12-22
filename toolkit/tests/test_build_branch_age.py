import unittest
from datetime import datetime, timedelta, timezone

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_branch_age import BranchAge
from botvaerk_checks.context.fixture import FixtureContext

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def run(days=None, config=None, repo="o/r", commits=None, head="claude/feat-1-x"):
    if commits is None:
        commits = [] if days is None else [{"sha": "a", "author_date": (NOW - timedelta(days=days)).isoformat()}]
    ctx = FixtureContext({"pr": {"head_ref": head}, "commits": commits, "config": config, "repo": repo})
    return BranchAge(now=lambda: NOW).run(ctx)


class BranchAgeTest(unittest.TestCase):
    def test_young_passes_and_boundaries(self):
        self.assertEqual(run(0.5).status, Status.PASS)
        self.assertEqual(run(1).status, Status.PASS)  # exactly warn_days is not above it
        self.assertEqual(run(1.01).status, Status.WARN)
        self.assertEqual(run(3).status, Status.WARN)
        self.assertEqual(run(3.01).status, Status.FAIL)

    def test_message_gives_age_and_action(self):
        f = run(5).findings[0]
        self.assertIn("5.0 days", f)
        self.assertIn("land it", f)
        self.assertIn("split", f)

    def test_first_commit_by_author_date_not_list_order(self):
        c = [{"sha": "n", "author_date": (NOW - timedelta(hours=1)).isoformat()},
             {"sha": "o", "author_date": (NOW - timedelta(days=4)).isoformat()}]
        self.assertEqual(run(commits=c).status, Status.FAIL)

    def test_z_suffix_and_naive_dates(self):
        self.assertEqual(run(commits=[{"author_date": "2026-12-10T12:00:00Z"}]).status, Status.FAIL)
        self.assertEqual(run(commits=[{"author_date": "2026-12-10T12:00:00"}]).status, Status.FAIL)

    def test_missing_first_commit_skips_with_reason(self):
        for c in ([], [{"sha": "x"}], [{"author_date": "garbage"}]):
            r = run(commits=c)
            self.assertEqual(r.status, Status.SKIP)
            self.assertTrue(r.findings[0])

    def test_params(self):
        cfg = {"params": {"build.branch-age": {"warn_days": 5, "block_days": 10}}}
        self.assertEqual(run(4, cfg).status, Status.PASS)
        self.assertEqual(run(6, cfg).status, Status.WARN)
        self.assertEqual(run(11, cfg).status, Status.FAIL)

    def test_local_only_warns_unless_block_local(self):
        self.assertEqual(run(30, repo=None).status, Status.WARN)
        cfg = {"params": {"build.branch-age": {"block_days": 3}}}
        self.assertEqual(run(30, cfg, repo=None).status, Status.WARN)  # block_days is not the local opt-in
        cfg = {"params": {"build.branch-age": {"block_local": True}}}
        self.assertEqual(run(30, cfg, repo=None).status, Status.FAIL)
        self.assertEqual(run(2, cfg, repo=None).status, Status.WARN)
        cfg = {"params": {"build.branch-age": {"block_local": False}}}
        self.assertEqual(run(30, cfg, repo=None).status, Status.WARN)
        self.assertEqual(run(30, cfg).status, Status.FAIL)  # CI blocks regardless

    def test_only_matching_branches_are_aged(self):
        for head in ("release", "main", "next", "sync/main-into-next", "dependabot/pip/x", ""):
            r = run(30, head=head)
            self.assertEqual(r.status, Status.SKIP, head)
            self.assertIn("claude/*", r.findings[0])
        self.assertEqual(run(30).status, Status.FAIL)

    def test_branches_param(self):
        for value in ("feature/*", ["x/*", "feature/*"]):
            cfg = {"params": {"build.branch-age": {"branches": value}}}
            self.assertEqual(run(30, cfg, head="feature/a").status, Status.FAIL)
            self.assertEqual(run(30, cfg).status, Status.SKIP)

    def test_wrong_param_types_are_config_errors(self):
        cases = [("warn_days", "1"), ("warn_days", None), ("block_days", "three"), ("block_days", True), ("block_days", [3]),
                 ("block_days", float("nan")), ("block_local", "false"), ("block_local", 1), ("branches", 3), ("branches", ""), ("branches", [1])]
        for key, bad in cases:
            for days in (30, None):  # reported even when there is nothing to measure
                r = run(days, {"params": {"build.branch-age": {key: bad}}})
                self.assertEqual(r.status, Status.FAIL, (key, bad))
                self.assertIn(f"config error: param '{key}' of build.branch-age", r.findings[0])

    def test_default_clock_is_real_now(self):
        old = [{"author_date": "2020-01-01T00:00:00Z"}]
        r = BranchAge().run(FixtureContext({"pr": {"head_ref": "claude/x"}, "commits": old, "repo": "o/r"}))
        self.assertEqual(r.status, Status.FAIL)
