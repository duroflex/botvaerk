"""Tests for stage_gates.py and test_report.py. Run: python3 -m unittest discover -s scripts"""
import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import stage_gates as sg  # noqa: E402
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


def status(c):
    results, w = sg.evaluate(c)
    return {g: s for g, s, _ in results}, results, w


class StageGates(unittest.TestCase):
    def test_all_present_passes(self):
        st, _, _ = status(ctx())
        self.assertEqual(set(st.values()), {"PASS"})

    def test_no_test_plan(self):
        st, results, _ = status(ctx(issue=ISSUE.split("## Test plan")[0] + "Built by: t | m\n"))
        self.assertEqual(st["test-plan"], "FAIL")
        self.assertIn("no 'Test plan' section", results[0][2][0])

    def test_plan_without_level(self):
        st, _, _ = status(ctx(issue=ISSUE.replace("AC2: e2e", "AC2: later")))
        self.assertEqual(st["test-plan"], "FAIL")

    def test_no_evidence(self):
        st, _, _ = status(ctx(pr="Closes #7\n\nDone."))
        self.assertEqual(st["evidence"], "FAIL")

    def test_no_qa_report(self):
        st, _, _ = status(ctx(qa=None))
        self.assertEqual(st["qa-report"], "FAIL")

    def test_qa_overall_fail_or_missing_evidence(self):
        self.assertEqual(status(ctx(qa=QA.replace("Overall: PASS", "Overall: FAIL")))[0]["qa-report"], "FAIL")
        self.assertEqual(status(ctx(qa=QA.replace("ran suite, 3 passed", "")))[0]["qa-report"], "FAIL")
        self.assertEqual(status(ctx(qa=QA.replace("| AC2 | PASS | e2e run output: ok |\n", "")))[0]["qa-report"], "FAIL")

    def test_same_thread_qa(self):
        st, _, _ = status(ctx(qa=QA.replace("thread-qa", "Thread-Dev")))
        self.assertEqual(st["qa-report"], "FAIL")

    def test_same_model_qa(self):
        st, _, _ = status(ctx(qa=QA.replace("model-b", "MODEL-A")))
        self.assertEqual(st["qa-report"], "FAIL")

    def test_built_by_in_build_plan_comment(self):
        c = ctx(issue=ISSUE.replace("Built by: thread-dev | model-a\n", ""))
        self.assertEqual(status(c)[0]["qa-report"], "FAIL")
        c["comments"].insert(0, {"body": "### Build plan (#7)\nBuilt by: thread-dev | model-a", "created_at": "2025"})
        self.assertEqual(status(c)[0]["qa-report"], "PASS")

    def test_failed_check_run(self):
        c = ctx()
        c["check_runs"] = [{"name": "unit", "conclusion": "failure"}, {"name": "stage-gates", "conclusion": "failure"}]
        results, _ = sg.evaluate(c)
        self.assertEqual(dict((g, s) for g, s, _ in results)["ci"], "FAIL")
        self.assertEqual(len(results[3][2]), 1)

    def waived(self, actor):
        ev = [{"event": "labeled", "label": {"name": "gate:waived"}, "actor": {"login": actor}, "created_at": "2026-02-01"}]
        pc = [{"body": "legacy PR, owner accepts", "user": {"login": actor}, "created_at": "2026-02-01"}]
        return ctx(pr="Closes #7", qa=None, labels=["gate:waived"], events=ev, pr_comments=pc)

    def test_waiver_by_owner(self):
        st, _, w = status(self.waived("Dad"))
        self.assertTrue(w["valid"])
        self.assertEqual(w["by"], "Dad")
        self.assertIn("legacy PR", w["reason"])
        self.assertNotIn("FAIL", st.values())
        self.assertIn("WAIVED", st.values())

    def test_waiver_by_non_owner_ignored(self):
        st, results, w = status(self.waived("mallory"))
        self.assertFalse(w["valid"])
        self.assertIn("FAIL", st.values())
        self.assertIn("waiver ignored", sg.render(results, w))

    def test_cli_fixture_exit_codes(self):
        with tempfile.TemporaryDirectory() as d:
            for name, c, rc in (("ok.json", ctx(), 0), ("bad.json", ctx(qa=None), 1)):
                p = os.path.join(d, name)
                with open(p, "w") as f:
                    json.dump(c, f)
                r = subprocess.run([sys.executable, os.path.join(HERE, "stage_gates.py"), "--fixture", p],
                                   capture_output=True, text=True)
                self.assertEqual(r.returncode, rc, r.stdout)
        self.assertIn("RESULT: FAIL (qa-report)", r.stdout)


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
            raise SystemExit(f"gh api {path} failed: 404")

        def fetch(repo, n):
            if n == 186:
                raise SystemExit(f"gh api repos/{repo}/pulls/{n} failed: HTTP 404")
            return {"fetched": n}

        prs, gaps = tr.collect_prs("o/r", commits, api, fetch)
        self.assertEqual(sorted(p["fetched"] for p in prs), [7, 205])
        self.assertEqual(gaps, ["#186 referenced in a commit subject is not a pull request"])
        out = tr.build_report(self.MAP, self.RUNS, "abc", [], "", gaps)
        self.assertIn("- #186 referenced in a commit subject is not a pull request", out)

    def test_collect_prs_other_errors_still_raise(self):
        def fetch(repo, n):
            raise SystemExit("gh api failed: 500")
        with self.assertRaises(SystemExit):
            tr.collect_prs("o/r", [self._commit("a", "x (#1)")], lambda p: [], fetch)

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


if __name__ == "__main__":
    unittest.main()
