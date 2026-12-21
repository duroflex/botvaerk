import unittest
from datetime import datetime, timedelta, timezone

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_branch_age import BranchAge
from botvaerk_checks.context.fixture import FixtureContext

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def run(days=None, config=None, repo="o/r", commits=None):
    if commits is None:
        commits = [] if days is None else [{"sha": "a", "author_date": (NOW - timedelta(days=days)).isoformat()}]
    ctx = FixtureContext({"pr": {}, "commits": commits, "config": config, "repo": repo})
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

    def test_local_default_only_warns_unless_configured(self):
        self.assertEqual(run(30, repo=None).status, Status.WARN)
        cfg = {"params": {"build.branch-age": {"block_days": 3}}}
        self.assertEqual(run(30, cfg, repo=None).status, Status.FAIL)

    def test_default_clock_is_real_now(self):
        old = [{"author_date": "2020-01-01T00:00:00Z"}]
        r = BranchAge().run(FixtureContext({"commits": old, "repo": "o/r"}))
        self.assertEqual(r.status, Status.FAIL)
