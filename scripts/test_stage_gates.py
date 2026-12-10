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


def qa_status(qa_text, **kw):
    return status(ctx(qa=qa_text, **kw))


class QaFindings(unittest.TestCase):
    """Regression tests for the independent QA review of PR #65."""

    def test_ci_latest_run_per_name_wins(self):
        c = ctx()
        c["check_runs"] = [
            {"id": 1, "name": "branch policy", "status": "completed", "conclusion": "failure", "started_at": "2026-01-01T13:38:28Z"},
            {"id": 2, "name": "branch policy", "status": "completed", "conclusion": "success", "started_at": "2026-01-01T13:39:09Z"}]
        self.assertEqual(status(c)[0]["ci"], "PASS")
        c["check_runs"].reverse()
        self.assertEqual(status(c)[0]["ci"], "PASS")
        c["check_runs"][0]["conclusion"], c["check_runs"][1]["conclusion"] = "failure", "success"  # latest by time now fails
        c["check_runs"] = [{"id": 1, "name": "x", "status": "completed", "conclusion": "success", "started_at": "2026-01-01T10:00:00Z"},
                           {"id": 2, "name": "x", "status": "completed", "conclusion": "failure", "started_at": "2026-01-01T11:00:00Z"}]
        self.assertEqual(status(c)[0]["ci"], "FAIL")

    def test_ci_latest_by_id_when_no_times(self):
        c = ctx()
        c["check_runs"] = [{"id": 9, "name": "x", "conclusion": "success"}, {"id": 3, "name": "x", "conclusion": "failure"}]
        self.assertEqual(status(c)[0]["ci"], "PASS")

    def test_ci_pending_is_not_passing(self):
        c = ctx()
        c["check_runs"] = [{"id": 1, "name": "unit", "status": "in_progress", "conclusion": None, "started_at": "2026-01-01T10:00:00Z"}]
        st, results, _ = status(c)
        self.assertEqual(st["ci"], "FAIL")
        self.assertIn("not finished", results[3][2][0])
        c["check_runs"] = [{"id": 1, "name": "stage-gates", "status": "in_progress", "conclusion": None}]
        self.assertEqual(status(c)[0]["ci"], "PASS")
        # a newer pending re-run hides an older green one
        c["check_runs"] = [{"id": 1, "name": "u", "status": "completed", "conclusion": "success", "started_at": "2026-01-01T10:00:00Z"},
                           {"id": 2, "name": "u", "status": "queued", "conclusion": None, "started_at": "2026-01-01T11:00:00Z"}]
        self.assertEqual(status(c)[0]["ci"], "FAIL")

    def test_overall_template_placeholder_fails(self):
        st, results, _ = qa_status(QA.replace("Overall: PASS", "Overall: PASS | FAIL"))
        self.assertEqual(st["qa-report"], "FAIL")
        self.assertTrue(any("PASS | FAIL" in e or "template" in e for e in results[2][2]))

    def test_overall_must_be_exactly_pass(self):
        for good in ("Overall: PASS", "overall: pass", "**Overall:** **PASS**", "- Overall: `PASS`"):
            self.assertEqual(qa_status(QA.replace("Overall: PASS", good))[0]["qa-report"], "PASS", good)
        for bad in ("Overall: PASS but flaky", "Overall: PASSED", "Overall: PASS | FAIL", "Overall:"):
            self.assertEqual(qa_status(QA.replace("Overall: PASS", bad))[0]["qa-report"], "FAIL", bad)

    def test_overall_concerns_is_not_a_pass(self):
        st, results, _ = qa_status(QA.replace("Overall: PASS", "Overall: CONCERNS"))
        self.assertEqual(st["qa-report"], "FAIL")
        self.assertTrue(any("CONCERNS" in e and "does not pass" in e for e in results[2][2]))
        self.assertEqual(sg.qa_summary(ctx()["issue"], ctx(qa=QA.replace("Overall: PASS", "Overall: CONCERNS"))["comments"])["verdict"], "CONCERNS")

    def test_model_names_normalised(self):
        issue = ISSUE.replace("model-a", "claude-sonnet-5-5")
        for alias in ("Sonnet 5.5", "sonnet-5-5", "SONNET 5.5", "claude-sonnet-5.5", "Claude Sonnet 5.5"):
            st, _, _ = qa_status(QA.replace("model-b", alias), issue=issue)
            self.assertEqual(st["qa-report"], "FAIL", alias)
        self.assertEqual(qa_status(QA.replace("model-b", "claude-opus-5-5"), issue=issue)[0]["qa-report"], "PASS")

    def test_thread_names_normalised(self):
        st, _, _ = qa_status(QA.replace("thread-qa", "Thread dev"))
        self.assertEqual(st["qa-report"], "FAIL")

    def test_one_line_test_plan_form(self):
        issue = ISSUE.split("## Test plan")[0] + "Test plan: AC1 unit (parse a fixture), AC2: e2e against synthetic data\nBuilt by: thread-dev | model-a\n"
        self.assertEqual(status(ctx(issue=issue))[0]["test-plan"], "PASS")
        no_level = issue.replace("AC2: e2e against synthetic data", "AC2: soon")
        self.assertEqual(status(ctx(issue=no_level))[0]["test-plan"], "FAIL")
        missing = issue.replace(", AC2: e2e against synthetic data", "")
        self.assertEqual(status(ctx(issue=missing))[0]["test-plan"], "FAIL")
        placeholder = ISSUE.split("## Test plan")[0] + "Test plan: <per acceptance criterion: level (unit, integration, e2e)>\n"
        self.assertEqual(status(ctx(issue=placeholder))[0]["test-plan"], "FAIL")

    def test_templates_carry_built_by_and_qa_by(self):
        root = os.path.join(HERE, "..", "plugins", "botvaerk", "skills", "factory", "references", "artifacts.md")
        with open(root) as f:
            text = f.read()
        build = text.split("### Build plan")[1].split("```")[0]
        qa = text.split("### QA report")[1].split("```")[0]
        self.assertIn("Built by: <thread> | <model>", build)
        self.assertIn("QA by: <thread> | <model>", qa)


def cr(id_, name, conclusion, suite=None, started="2026-01-01T10:00:00Z", **kw):
    d = {"id": id_, "name": name, "status": "completed", "conclusion": conclusion, "started_at": started}
    if suite is not None:
        d["check_suite"] = {"id": suite}
    d.update(kw)
    return d


class WorkflowDedupe(unittest.TestCase):
    """Same job name in different workflows must not hide a failure (QA re-run of #61)."""

    def ci(self, runs):
        c = ctx()
        c["check_runs"] = runs
        return status(c)[0]["ci"]

    def test_self_check_name_is_exact(self):
        self.assertEqual(self.ci([cr(1, "stage-gates", "failure"), cr(2, "Stage Gates", "failure")]), "PASS")
        self.assertEqual(self.ci([cr(1, "stage-gates-evil", "failure")]), "FAIL")
        self.assertEqual(self.ci([cr(1, "my stage-gates test", "failure")]), "FAIL")
        self.assertEqual(self.ci([cr(1, "stage gates 2", "failure", workflow="x")]), "FAIL")

    def test_self_check_name_override(self):
        old = sg.SELF_CHECK_NAMES
        try:
            sg.SELF_CHECK_NAMES = ("gate",)
            self.assertEqual(self.ci([cr(1, "gate", "failure")]), "PASS")
            self.assertEqual(self.ci([cr(1, "stage-gates", "failure")]), "FAIL")
        finally:
            sg.SELF_CHECK_NAMES = old

    def test_incomplete_newest_run_without_checks_is_pending(self):
        wf = [{"id": 10, "workflow_id": 7, "check_suite_id": 100, "status": "completed"},
              {"id": 11, "workflow_id": 7, "check_suite_id": 101, "status": "queued", "name": "CI"}]
        scoped = sg.scope_check_runs([cr(1, "check", "failure", suite=100)], wf)
        self.assertEqual(self.ci(scoped), "FAIL")
        self.assertIn("not finished", sg.check_ci(scoped)[0])
        self.assertEqual(len(scoped), 1)

    def test_failure_in_other_workflow_is_kept(self):
        self.assertEqual(self.ci([cr(1, "check", "failure", suite=100), cr(2, "check", "success", suite=200)]), "FAIL")
        self.assertEqual(self.ci([cr(2, "check", "success", suite=200), cr(1, "check", "failure", suite=100)]), "FAIL")
        self.assertEqual(self.ci([cr(1, "check", "failure", workflow="a"), cr(2, "check", "success", workflow="b")]), "FAIL")

    def test_six_workflows_one_failing(self):
        runs = [cr(i, "check", "failure" if i == 3 else "success", suite=100 + i) for i in range(1, 7)]
        self.assertEqual(self.ci(runs), "FAIL")

    def test_rerun_same_workflow_supersedes(self):
        runs = [cr(1, "check", "failure", workflow="a", started="2026-01-01T10:00:00Z"),
                cr(2, "check", "success", workflow="a", started="2026-01-01T11:00:00Z"),
                cr(3, "check", "success", workflow="b")]
        self.assertEqual(self.ci(runs), "PASS")
        same_suite = [cr(1, "check", "failure", suite=5), cr(2, "check", "success", suite=5, started="2026-01-01T11:00:00Z")]
        self.assertEqual(self.ci(same_suite), "PASS")

    def test_scope_to_latest_run_per_workflow(self):
        wf = [{"id": 10, "workflow_id": 7, "check_suite_id": 100, "run_attempt": 1},
              {"id": 11, "workflow_id": 7, "check_suite_id": 101, "run_attempt": 1},
              {"id": 20, "workflow_id": 8, "check_suite_id": 200, "run_attempt": 1}]
        runs = [cr(1, "check", "failure", suite=100), cr(2, "check", "success", suite=101, started="2026-01-01T11:00:00Z"),
                cr(3, "check", "failure", suite=200),
                cr(4, "old-job", "failure", suite=100)]  # job of a superseded run disappears
        scoped = sg.scope_check_runs(runs, wf)
        self.assertEqual(sorted(r["id"] for r in scoped), [2, 3])
        self.assertEqual(self.ci(scoped), "FAIL")
        self.assertEqual(self.ci(sg.scope_check_runs(runs[:2], wf)), "PASS")

    def test_report_runs_for_sha_latest_per_workflow(self):
        def lister(path, key=None):
            return [{"id": 10, "workflow_id": 7}, {"id": 11, "workflow_id": 7}, {"id": 20, "workflow_id": 8}, {"id": 21}]
        self.assertEqual(tr.run_ids_for_sha("o/r", "abc", lister), [11, 20, 21])

    def test_overall_twice_is_rejected(self):
        st, results, _ = qa_status(QA + "\nOverall: FAIL\n")
        self.assertEqual(st["qa-report"], "FAIL")
        self.assertTrue(any("more than one" in e for e in results[2][2]))
        st, results, _ = qa_status(QA.replace("Overall: PASS", "Overall: FAIL") + "\nOverall: PASS\n")
        self.assertEqual(st["qa-report"], "FAIL")

    def test_thread_name_containment_not_independent(self):
        self.assertTrue(sg.names_clash("feat-61", "feat-61-qa"))
        self.assertTrue(sg.names_clash("Build thread", "build"))
        self.assertFalse(sg.names_clash("alpha", "beta"))
        self.assertFalse(sg.names_clash("", "beta"))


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
