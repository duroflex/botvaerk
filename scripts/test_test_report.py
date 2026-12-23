"""Tests for test_report.py. Run: python3 -m unittest discover -s scripts"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_report as tr  # noqa: E402

ISSUE = """## Story
x
## Acceptance criteria
- AC1: it works
- AC2: it fails safely
## Test plan
- AC1: unit
- AC2: e2e
Built by: thread-dev | model-a
"""
PR = "Closes #7\n\n## How it was verified\n```\nRan 3 tests\nOK\n```\n"
QA = """### QA report (#7)
Environment and version: test
| Acceptance criterion | Verdict (PASS / FAIL) | Evidence |
|---|---|---|
| AC1 | PASS | ran suite, 3 passed |
| AC2 | PASS | e2e run output: ok |
Overall: PASS
QA by: thread-qa | model-b
"""


def ctx(issue=ISSUE, pr=PR, qa=QA, labels=(), events=(), pr_comments=()):
    comments = [{"body": qa, "user": {"login": "bot"}, "created_at": "2026-01-01"}] if qa else []
    return {
        "repo_owner": "dad",
        "pr": {"number": 8, "title": "t", "body": pr, "labels": [{"name": n} for n in labels], "head": {"sha": "abc"}},
        "issue": {"number": 7, "body": issue, "labels": []},
        "comments": comments, "pr_comments": list(pr_comments), "events": list(events), "check_runs": [],
    }


class TestReport(unittest.TestCase):
    MAP = {"unit": ["checks"], "integration": [], "e2e": ["playwright"]}
    RUNS = [{"name": "checks", "status": "completed", "conclusion": "success", "output": {"summary": "Ran 12 tests\nOK"}},
            {"name": "playwright (chromium)", "status": "completed", "conclusion": "failure", "output": {"summary": "4 passed, 1 failed"}}]

    def test_tables_and_missing(self):
        good, bad = ctx(), ctx(qa=None, pr="Closes #7\nno proof")
        bad["pr"]["number"] = 9
        rows = [tr.pr_row(good), tr.pr_row(bad)]
        out = tr.build_report(self.MAP, self.RUNS, "abc", rows)
        self.assertIn("| unit | checks | PASS | total 12 |", out)
        self.assertIn("| e2e | playwright | FAIL | passed 4, failed 1, total 5 |", out)
        self.assertIn("| integration | (none mapped) | MISSING | - |", out)
        self.assertIn("| #8 | #7 | yes | yes | PASS | yes |", out)
        self.assertIn("| #9 | #7 | yes | no | MISSING | n/a |", out)
        self.assertIn("- PR #9: no evidence, QA MISSING", out)
        self.assertIn("- no CI job is mapped to the integration level", out)
        self.assertIn("- e2e job 'playwright' is FAIL on the head commit", out)

    def test_not_independent_is_flagged(self):
        row = tr.pr_row(ctx(qa=QA.replace("model-b", "model-a")))
        self.assertEqual((row["verdict"], row["independent"]), ("FAIL", "no"))

    def test_load_map_from_profile(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "profile.md")
            with open(p, "w") as f:
                f.write('# P\n## Test jobs in CI map\ntext\n```json\n{"unit": ["checks"]}\n```\n## Next\n```json\n{"x": 1}\n```\n')
            self.assertEqual(tr.load_map(p), {"unit": ["checks"]})

    @staticmethod
    def _commit(sha, subject):
        return {"sha": sha, "commit": {"message": subject + "\n\nbody"}}

    def test_subject_parsing_squash_and_merge(self):
        self.assertEqual(tr.subject_pr_numbers("Add thing (#12)"), [12])
        self.assertEqual(tr.subject_pr_numbers("Merge pull request #205 from o/claude/x\n\nbody"), [205])
        self.assertEqual(tr.subject_pr_numbers("plain commit"), [])

    def test_collect_prs_merge_commits_not_a_pr_and_api(self):
        commits = [self._commit("a", "Merge pull request #205 from o/b"),
                   self._commit("b", "Fix (#186)"),
                   self._commit("c", "Squash (#7)"),
                   self._commit("d", "branch commit of 205"),
                   self._commit("e", "no ref")]

        def api(path):
            if path.endswith("/commits/c/pulls"):
                return [{"number": 7, "merged_at": "2026-01-01"}]
            if path.endswith("/commits/d/pulls"):
                return [{"number": 205, "merged_at": "2026-01-01"}]
            raise SystemExit(f"gh api {path} failed: Not Found (HTTP 404)")

        def fetch(repo, n):
            if n == 186:
                raise SystemExit(f"gh api repos/{repo}/pulls/{n} failed: HTTP 404")
            return {"fetched": n}

        prs, gaps = tr.collect_prs("o/r", commits, api, fetch)
        self.assertEqual(sorted(p["fetched"] for p in prs), [7, 205])
        self.assertEqual(gaps, ["#186 referenced in a commit subject is not a pull request"])
        out = tr.build_report(self.MAP, self.RUNS, "abc", [], "", gaps)
        self.assertIn("- #186 referenced in a commit subject is not a pull request", out)

    def test_collect_prs_other_errors_are_listed_in_gaps(self):
        def fetch(repo, n):
            raise SystemExit("gh api failed: 500")
        prs, gaps = tr.collect_prs("o/r", [self._commit("a", "x (#1)")], lambda p: [], fetch, sleep=lambda s: None)
        self.assertEqual(prs, [])
        self.assertEqual(gaps, ["PR #1: lookup failed (gh api failed: 500)"])

    def test_find_run_matches_reusable_job_names(self):
        runs = [{"name": "checks / checks"}, {"name": "ci / playwright (chromium)"}, {"name": "other"}]
        self.assertEqual(tr.find_run(runs, "checks")["name"], "checks / checks")
        self.assertEqual(tr.find_run(runs, "playwright")["name"], "ci / playwright (chromium)")
        self.assertIsNone(tr.find_run(runs, "unchecks"))

    def test_jobs_fixture_and_pending(self):
        jobs = [{"name": "checks / checks", "status": "completed", "conclusion": "success"},
                {"name": "playwright", "status": "in_progress", "conclusion": None}]
        out = tr.build_report(self.MAP, jobs, "abc", [])
        self.assertIn("| unit | checks | PASS | n/a |", out)
        self.assertIn("| e2e | playwright | PENDING | n/a |", out)

    def test_zero_check_runs_gap(self):
        self.assertEqual(tr.no_check_runs_gap([], "abc"), ["no check runs on abc: pass --run-id of the CI run to report"])
        self.assertEqual(tr.no_check_runs_gap(self.RUNS, "abc"), [])

    def _cli(self, fixture):
        with tempfile.TemporaryDirectory() as d:
            m, fx = os.path.join(d, "m.json"), os.path.join(d, "fx.json")
            with open(m, "w") as f:
                json.dump(self.MAP, f)
            with open(fx, "w") as f:
                json.dump(fixture, f)
            return subprocess.run([sys.executable, os.path.join(HERE, "test_report.py"), "--map", m, "--fixture", fx],
                                  capture_output=True, text=True)

    def test_cli_fixture_jobs_key_and_notice(self):
        r = self._cli({"head_sha": "abc", "jobs": [{"name": "checks / checks", "status": "completed", "conclusion": "success"}]})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("| unit | checks | PASS | n/a |", r.stdout)
        self.assertNotIn("--run-id", r.stdout)
        r = self._cli({"head_sha": "abc", "check_runs": []})
        self.assertIn("- no check runs on abc: pass --run-id of the CI run to report", r.stdout)

    def test_cli_fixture(self):
        with tempfile.TemporaryDirectory() as d:
            m, fx = os.path.join(d, "m.json"), os.path.join(d, "fx.json")
            with open(m, "w") as f:
                json.dump(self.MAP, f)
            with open(fx, "w") as f:
                json.dump({"head_sha": "abc", "check_runs": self.RUNS, "prs": [ctx(qa=None)]}, f)
            r = subprocess.run([sys.executable, os.path.join(HERE, "test_report.py"), "--map", m, "--fixture", fx],
                               capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("MISSING", r.stdout)
        self.assertIn("## Gaps", r.stdout)


class CallVolume(unittest.TestCase):
    @staticmethod
    def _commit(sha, subject):
        return {"sha": sha, "commit": {"message": subject}}

    def test_subject_first_makes_no_per_commit_calls(self):
        commits = [self._commit(f"s{i}", f"thing (#{i + 1})") for i in range(311)]
        calls = []
        api = lambda path: calls.append(path) or []
        prs, gaps = tr.collect_prs("o/r", commits, api, lambda repo, n: {"n": n})
        self.assertEqual([c for c in calls if "/pulls" in c], [])
        self.assertEqual(len(prs), 100)
        self.assertEqual([p["n"] for p in prs], list(range(212, 312)))  # 100 most recent, input order

    def test_unnamed_commits_use_api_and_order_is_kept(self):
        commits = [self._commit("a", "x (#5)"), self._commit("b", "plain"), self._commit("c", "y (#5)"),
                   self._commit("d", "plain2")]
        calls = []

        def api(path):
            calls.append(path)
            return [{"number": 9 if path.endswith("/b/pulls") else 3, "merged_at": "x"}]

        prs, gaps = tr.collect_prs("o/r", commits, api, lambda repo, n: {"n": n})
        self.assertEqual([p["n"] for p in prs], [5, 9, 3])  # #5 once, then API results in commit order
        self.assertEqual(sorted(calls), ["repos/o/r/commits/b/pulls", "repos/o/r/commits/d/pulls"])
        self.assertEqual(gaps, [])

    def test_cap_of_100_prs_adds_gap_line(self):
        commits = [self._commit(f"s{i}", f"thing (#{i + 1})") for i in range(150)]
        prs, gaps = tr.collect_prs("o/r", commits, lambda p: [], lambda repo, n: {"n": n})
        self.assertEqual(len(prs), 100)
        self.assertEqual(prs[0]["n"], 51)
        self.assertEqual(len(gaps), 1)
        self.assertIn("skipped 50", gaps[0])
        self.assertIn("100 most recent", gaps[0])

    def test_no_cap_line_under_limits(self):
        commits = [self._commit(f"s{i}", f"thing (#{i + 1})") for i in range(100)]
        prs, gaps = tr.collect_prs("o/r", commits, lambda p: [], lambda repo, n: {"n": n})
        self.assertEqual((len(prs), gaps), (100, []))

    def test_gh_timeout_is_a_clean_error(self):
        seen = {}

        def fake_run(cmd, **kw):
            seen.update(kw)
            raise subprocess.TimeoutExpired(cmd, kw["timeout"])

        orig = tr.subprocess.run
        tr.subprocess.run = fake_run
        try:
            with self.assertRaises(SystemExit) as cm:
                tr.gh_api("repos/o/r/compare/a...b")
        finally:
            tr.subprocess.run = orig
        self.assertIn("timed out after 60s", str(cm.exception))
        self.assertEqual(seen["timeout"], 60)
        self.assertEqual(seen["stdin"], subprocess.DEVNULL)

    def test_progress_line_on_stderr(self):
        import io
        buf, old = io.StringIO(), sys.stderr
        sys.stderr = buf
        try:
            tr.progress("compare", commits=3, prs=0)
        finally:
            sys.stderr = old
        self.assertRegex(buf.getvalue(), r"^\[test_report\] commits=3 prs=0 api_calls=\d+ elapsed=[\d.]+s")


class LookupFailures(unittest.TestCase):
    RATE = "gh api x failed: HTTP 403: You have exceeded a secondary rate limit\nsecond line"

    @staticmethod
    def _commit(sha, subject):
        return {"sha": sha, "commit": {"message": subject}}

    def setUp(self):
        self.sleeps = []

    def run_collect(self, commits, api, fetch):
        return tr.collect_prs("o/r", commits, api, fetch, sleep=self.sleeps.append)

    def test_rate_limited_commit_lookup_is_listed_in_gaps(self):
        commits = [self._commit("aaaaaaaaaa", "x (#5)"), self._commit("bbbbbbbbbbbb", "direct merge of PR 9")]

        def api(path):
            raise SystemExit(self.RATE)

        prs, gaps = self.run_collect(commits, api, lambda repo, n: {"n": n})
        self.assertEqual([p["n"] for p in prs], [5])
        self.assertEqual(len(gaps), 1)
        self.assertIn("bbbbbbb", gaps[0])
        self.assertNotIn("bbbbbbbb", gaps[0])
        self.assertIn("HTTP 403: You have exceeded a secondary rate limit", gaps[0])
        self.assertNotIn("second line", gaps[0])
        self.assertEqual(self.sleeps, [2, 5])
        out = tr.build_report({}, [], "abc", [], "", gaps)
        self.assertIn("rate limit", out)

    def test_failed_pr_fetch_is_listed_and_others_reported(self):
        commits = [self._commit("a", "x (#1)"), self._commit("b", "y (#2)"), self._commit("c", "z (#3)")]

        def fetch(repo, n):
            if n == 2:
                raise SystemExit(self.RATE)
            return {"n": n}

        prs, gaps = self.run_collect(commits, lambda p: [], fetch)
        self.assertEqual([p["n"] for p in prs], [1, 3])
        self.assertEqual(len(gaps), 1)
        self.assertIn("PR #2", gaps[0])
        self.assertIn("lookup failed", gaps[0])
        self.assertIn("rate limit", gaps[0])

    def test_non_systemexit_exception_is_also_listed(self):
        def fetch(repo, n):
            raise ValueError("boom\nmore")

        prs, gaps = self.run_collect([self._commit("a", "x (#1)")], lambda p: [], fetch)
        self.assertEqual(prs, [])
        self.assertEqual(len(gaps), 1)
        self.assertIn("PR #1", gaps[0])
        self.assertIn("boom", gaps[0])
        self.assertNotIn("more", gaps[0])

    def test_retry_succeeds_on_second_attempt(self):
        attempts = []

        def fetch(repo, n):
            attempts.append(n)
            if len(attempts) == 1:
                raise SystemExit("gh api failed: HTTP 502 Bad Gateway")
            return {"n": n}

        prs, gaps = self.run_collect([self._commit("a", "x (#1)")], lambda p: [], fetch)
        self.assertEqual(prs, [{"n": 1}])
        self.assertEqual(gaps, [])
        self.assertEqual(attempts, [1, 1])
        self.assertEqual(self.sleeps, [2])

    def test_gives_up_after_three_attempts(self):
        attempts = []

        def fetch(repo, n):
            attempts.append(n)
            raise SystemExit("gh api failed: HTTP 429 too many requests")

        prs, gaps = self.run_collect([self._commit("a", "x (#1)")], lambda p: [], fetch)
        self.assertEqual(prs, [])
        self.assertEqual(len(attempts), 3)
        self.assertEqual(self.sleeps, [2, 5])
        self.assertIn("PR #1", gaps[0])

    def test_non_retryable_error_is_not_retried(self):
        attempts = []

        def fetch(repo, n):
            attempts.append(n)
            raise SystemExit("gh api failed: HTTP 401 bad credentials")

        prs, gaps = self.run_collect([self._commit("a", "x (#1)")], lambda p: [], fetch)
        self.assertEqual(attempts, [1])
        self.assertEqual(self.sleeps, [])
        self.assertIn("PR #1", gaps[0])

    def test_timeout_still_raises_and_is_not_retried(self):
        attempts = []

        def fetch(repo, n):
            attempts.append(n)
            raise SystemExit("gh api x timed out after 60s")

        with self.assertRaises(SystemExit):
            self.run_collect([self._commit("a", "x (#1)")], lambda p: [], fetch)
        self.assertEqual(attempts, [1])

        def api(path):
            raise SystemExit("gh api x timed out after 60s")

        with self.assertRaises(SystemExit):
            self.run_collect([self._commit("a", "plain")], api, lambda repo, n: {"n": n})

    def test_404_commit_lookup_stays_silent(self):
        def api(path):
            raise SystemExit("gh api failed: HTTP 404 Not Found")

        prs, gaps = self.run_collect([self._commit("a", "plain")], api, lambda repo, n: {"n": n})
        self.assertEqual((prs, gaps), ([], []))


class StatusDetection(unittest.TestCase):
    """404 and retry detection read the HTTP status, never digits inside a sha or PR number."""

    @staticmethod
    def _commit(sha, subject):
        return {"sha": sha, "commit": {"message": subject}}

    def setUp(self):
        self.sleeps = []

    def run_collect(self, commits, api, fetch):
        return tr.collect_prs("o/r", commits, api, fetch, sleep=self.sleeps.append)

    def test_rate_limit_on_sha_with_404_is_a_gap_and_retried(self):
        def api(path):
            raise SystemExit(f"gh api {path} failed: rate limit exceeded for commits/ab404cd/pulls")

        prs, gaps = self.run_collect([self._commit("ab404cdef0", "plain")], api, lambda repo, n: {"n": n})
        self.assertEqual(prs, [])
        self.assertEqual(len(gaps), 1)
        self.assertIn("ab404cd", gaps[0])
        self.assertIn("PR lookup failed", gaps[0])
        self.assertEqual(self.sleeps, [2, 5])

    def test_rate_limited_fetch_of_pr_1404_is_lookup_failed_not_not_a_pr(self):
        def fetch(repo, n):
            raise SystemExit(f"gh api repos/o/r/pulls/{n} failed: secondary rate limit (HTTP 403)")

        prs, gaps = self.run_collect([self._commit("a", "x (#1404)")], lambda p: [], fetch)
        self.assertEqual(prs, [])
        self.assertEqual(len(gaps), 1)
        self.assertNotIn("not a pull request", gaps[0])
        self.assertIn("1404", gaps[0])

    def test_real_http_404_on_commit_lookup_is_silent_even_with_404_sha(self):
        def api(path):
            raise SystemExit(f"gh api {path} failed: Not Found (HTTP 404)")

        prs, gaps = self.run_collect([self._commit("ab404cdef0", "plain")], api, lambda repo, n: {"n": n})
        self.assertEqual((prs, gaps), ([], []))
        self.assertEqual(self.sleeps, [])

    def test_real_http_404_on_pr_fetch_is_not_a_pull_request(self):
        def fetch(repo, n):
            raise SystemExit("gh api repos/o/r/pulls/1404 failed: Not Found (HTTP 404)")

        prs, gaps = self.run_collect([self._commit("a", "x (#1404)")], lambda p: [], fetch)
        self.assertEqual(gaps, ["#1404 referenced in a commit subject is not a pull request"])

    def test_sha_with_500_is_not_retried_as_5xx(self):
        def api(path):
            raise SystemExit(f"gh api repos/o/r/commits/ab500cd/pulls failed: HTTP 401 Bad credentials")

        prs, gaps = self.run_collect([self._commit("ab500cdef0", "plain")], api, lambda repo, n: {"n": n})
        self.assertEqual(len(gaps), 1)
        self.assertEqual(self.sleeps, [])

    def test_pr_number_429_or_500_in_path_is_not_retried(self):
        def fetch(repo, n):
            raise SystemExit(f"gh api repos/o/r/pulls/{n} failed: Bad credentials (HTTP 401)")

        _, gaps = self.run_collect([self._commit("a", "x (#429)"), self._commit("b", "y (#500)")],
                                   lambda p: [], fetch)
        self.assertEqual(len(gaps), 2)
        self.assertEqual(self.sleeps, [])

    def test_real_http_502_is_still_retried(self):
        def api(path):
            raise SystemExit("gh api x failed: Bad Gateway (HTTP 502)")

        self.run_collect([self._commit("a", "plain")], api, lambda repo, n: {"n": n})
        self.assertEqual(self.sleeps, [2, 5])


class Followups(unittest.TestCase):
    """#282 and #288."""

    def test_built_by_only_in_the_pr_body_counts(self):
        issue = ISSUE.replace("Built by: thread-dev | model-a\n", "")
        row = tr.pr_row(ctx(issue=issue, pr=PR + "\nBuilt by: thread-dev | model-a\n"))
        self.assertEqual((row["verdict"], row["independent"]), ("PASS", "yes"))

    def test_failed_lookups_are_unknown_rows(self):
        commits = [{"sha": "a", "commit": {"message": "x (#2)"}}, {"sha": "bbbbbbbbbb", "commit": {"message": "plain"}}]

        def fail(*args):
            raise SystemExit("gh api failed: Bad credentials (HTTP 401)")

        unknown = []
        _, gaps = tr.collect_prs("o/r", commits, fail, fail, unknown=unknown)
        out = tr.build_report({}, [], "abc", [], "", gaps, unknown)
        self.assertIn("| #2 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN |", out)
        self.assertIn("| commit bbbbbbb | UNKNOWN |", out)
        self.assertNotIn("No merged PRs", out)

    def test_range_of_466_commits_is_paged_to_the_end(self):
        commits = [{"sha": f"s{i}", "commit": {"message": f"thing (#{i + 1})"}} for i in range(466)]

        def api(path):
            if "/compare/" in path:
                page = int(path.rsplit("&page=", 1)[1])
                return {"total_commits": 466, "commits": commits[(page - 1) * 100:page * 100]}
            return {"sha": "head"} if path.endswith("/commits/b") else []

        orig = tr.gh_api, tr.gh_list, tr.fetch_pr_context
        tr.gh_api, tr.gh_list, tr.fetch_pr_context = api, lambda path, key=None: [], lambda repo, n: {"n": n}
        try:
            self.assertEqual(tr.compare_commits("o/r", "a", "b", api), (commits, 466))
            _, _, prs, gaps = tr.from_github("o/r", "a", "b")
        finally:
            tr.gh_api, tr.gh_list, tr.fetch_pr_context = orig
        self.assertEqual(prs[-1], {"n": 466})
        self.assertFalse([g for g in gaps if "compare API" in g])
        self.assertIn("466 commits and 466 distinct PRs", "\n".join(gaps))


class RunIdsForSha(unittest.TestCase):
    def test_report_runs_for_sha_latest_per_workflow(self):
        def lister(path, key=None):
            return [{"id": 10, "workflow_id": 7}, {"id": 11, "workflow_id": 7}, {"id": 20, "workflow_id": 8}, {"id": 21}]
        self.assertEqual(tr.run_ids_for_sha("o/r", "abc", lister), [11, 20, 21])


class ReportFindings(unittest.TestCase):
    MAP = {"unit": ["checks"], "integration": [], "e2e": []}

    @staticmethod
    def job(name, conclusion="success", status_="completed", **kw):
        return dict({"name": name, "status": status_, "conclusion": conclusion}, **kw)

    def test_same_name_jobs_aggregate(self):
        self.assertEqual(tr.job_status(tr.find_run([self.job("check"), self.job("check", "failure")], "check")), "FAIL")
        self.assertEqual(tr.job_status(tr.find_run([self.job("check", "failure"), self.job("check")], "check")), "FAIL")
        self.assertEqual(tr.job_status(tr.find_run([self.job("check"), self.job("check", None, "in_progress")], "check")), "PENDING")
        self.assertEqual(tr.job_status(tr.find_run([self.job("check"), self.job("check")], "check")), "PASS")
        out = tr.build_report({"unit": ["check"], "integration": [], "e2e": []},
                              [self.job("check"), self.job("check", "failure")], "abc", [])
        self.assertIn("| unit | check | FAIL |", out)

    def test_duplicate_rows_deduped(self):
        mapping = {"unit": ["checks", "checks / checks"], "integration": [], "e2e": []}
        out = tr.build_report(mapping, [self.job("checks / checks")], "abc", [])
        self.assertEqual(out.count("| unit |"), 1)

    def test_run_id_list_parsing(self):
        self.assertEqual(tr.parse_run_ids(["1", "2,3", " 4 ", "2"]), [1, 2, 3, 4])
        self.assertEqual(tr.parse_run_ids(None), [])

    def test_jobs_merged_from_several_runs_and_sha(self):
        calls = []

        def lister(path, key=None):
            calls.append(path)
            if "actions/runs?head_sha=abc" in path:
                return [{"id": 10}, {"id": 11}]
            if path.endswith("/runs/10/jobs"):
                return [{"id": 100, "name": "check-a / check"}]
            if path.endswith("/runs/11/jobs"):
                return [{"id": 101, "name": "check-b / check"}, {"id": 100, "name": "check-a / check"}]
            if path.endswith("/runs/12/jobs"):
                return [{"id": 102, "name": "x"}]
            raise AssertionError(path)

        ids = tr.parse_run_ids(["12"]) + tr.run_ids_for_sha("o/r", "abc", lister)
        self.assertEqual(ids, [12, 10, 11])
        jobs = tr.jobs_for_runs("o/r", ids, lister)
        self.assertEqual(sorted(j["id"] for j in jobs), [100, 101, 102])

    def test_cli_flags_exist(self):
        r = subprocess.run([sys.executable, os.path.join(HERE, "test_report.py"), "--help"], capture_output=True, text=True)
        self.assertIn("--run-id", r.stdout)
        self.assertIn("--workflow-runs-for-sha", r.stdout)

    def test_counts_from_annotations(self):
        run = self.job("checks", output={"summary": "", "annotations": [{"message": "Ran 54 tests in 2s"}]})
        self.assertEqual(tr.counts(run), {"total": 54})
        out = tr.build_report(self.MAP, [run], "abc", [])
        self.assertIn("| unit | checks | PASS | total 54 |", out)

    def test_counts_summed_over_same_name_jobs(self):
        runs = [self.job("checks", output={"summary": "Ran 2 tests"}), self.job("checks", output={"summary": "Ran 3 tests"})]
        self.assertIn("| unit | checks | PASS | total 5 |", tr.build_report(self.MAP, runs, "abc", []))

    def test_enrich_fetches_annotations_for_mapped_jobs_only(self):
        runs = [self.job("checks", id=1, output={"annotations_count": 1}), self.job("other", id=2, output={"annotations_count": 1}),
                self.job("checks", id=3, output={"summary": "Ran 9 tests"})]
        asked = []

        def api(path):
            asked.append(path)
            return [{"message": "Ran 7 tests"}]

        tr.enrich_annotations("o/r", runs, self.MAP, api)
        self.assertEqual(asked, ["repos/o/r/check-runs/1/annotations"])
        self.assertEqual(tr.counts(runs[0]), {"total": 7})


if __name__ == "__main__":
    unittest.main()
