import contextlib
import io
import unittest

from botvaerk_rc import cut_rc

from .fake_gh import ApiError, FakeApi

WF = ("checks.yml", "security.yml", "gate.yml")   # workflows to dispatch in these tests
PR_INPUT = ("gate.yml",)
CLI = ["--check-workflows", "checks.yml security.yml gate.yml", "--pr-input-workflows", "gate.yml"]


def api_with(batches, subs, ahead=3, rc_exists=False, open_prs=None):
    api = FakeApi()
    api.on("GET", "repos/o/r/git/ref/heads/rc/", {"object": {"sha": "rcsha0"}} if rc_exists else ApiError(404, "Not Found"))
    api.on("GET", "repos/o/r/git/ref/heads/main", {"object": {"sha": "mainsha"}})
    api.on("POST", "repos/o/r/git/refs", {})
    api.on("GET", "repos/o/r/git/matching-refs/heads/batch/", [{"ref": f"refs/heads/{b}"} for b in batches])
    for n, v in subs.items():
        api.on("GET", f"repos/o/r/issues/{n}/sub_issues", v)
    api.on("GET", "repos/o/r/compare/", {"ahead_by": ahead})
    api.on("GET", "repos/o/r/pulls?", open_prs or [])
    api.on("POST", "repos/o/r/pulls", {"number": 77})
    api.on("POST", "repos/o/r/issues/", {})
    api.on("GET", "repos/o/r/pulls/", {"head": {"ref": "batch/5-a", "sha": "h" * 40}})
    api.on("GET", "repos/o/r/actions/workflows/", {"total_count": 0, "workflow_runs": []})
    api.on("POST", "repos/o/r/actions/workflows/", {})
    return api


RUN = {"event": "workflow_dispatch", "head_sha": "h" * 40, "head_branch": "batch/5-a", "display_title": "gate #40"}
CLOSED = [{"number": 1, "state": "closed"}, {"number": 2, "state": "closed"}]


class CutRcTest(unittest.TestCase):
    def test_parse_issue(self):
        self.assertEqual(cut_rc.parse_issue("batch/255-rc-flow"), 255)
        for bad in ("batch/rc-flow", "batch/12", "claude/feat-1-x", "batch/12-", "xbatch/12-a", "batch/12-a\n", None):
            self.assertIsNone(cut_rc.parse_issue(bad), bad)

    def test_valid_date_is_a_real_whole_date(self):
        self.assertTrue(cut_rc.valid_date("2028-02-29"))
        for bad in ("2026-02-30", "2026-13-01", "2026-12-10\n", "2026-1-10", "", None, "20261210"):
            self.assertFalse(cut_rc.valid_date(bad), bad)

    def test_all_closed_is_ready(self):
        self.assertTrue(cut_rc.batch_ready(api_with([], {5: CLOSED}), 5)[0])

    def test_open_sub_issue_not_ready(self):
        ok, why = cut_rc.batch_ready(api_with([], {5: CLOSED + [{"number": 3, "state": "open"}]}), 5)
        self.assertFalse(ok)
        self.assertIn("#3", why)

    def test_zero_sub_issues_not_ready(self):
        ok, why = cut_rc.batch_ready(api_with([], {5: []}), 5)
        self.assertFalse(ok)
        self.assertIn("zero", why)

    def test_api_failure_fails_closed(self):
        ok, why = cut_rc.batch_ready(api_with([], {5: ApiError(502, "bad gateway")}), 5)
        self.assertFalse(ok)
        self.assertIn("failing closed", why)

    def test_labels_are_not_read(self):
        # an issue whose sub-issues are open stays not ready even if it were labelled done
        sub = [{"number": 3, "state": "open", "labels": [{"name": "done"}]}]
        self.assertFalse(cut_rc.batch_ready(api_with([], {5: sub}), 5)[0])

    def test_cut_creates_rc_and_prs_for_ready_batches_only(self):
        api = api_with(["batch/5-a", "batch/6-b", "batch/zzz"], {5: CLOSED, 6: [{"state": "open", "number": 9}]})
        rc, rows = cut_rc.cut(api, "2026-12-10", workflows=WF, pr_input=PR_INPUT)
        self.assertEqual(rc, "rc/2026-12-10")
        self.assertEqual(api.made("POST", "repos/o/r/git/refs")[0][2], {"ref": "refs/heads/rc/2026-12-10", "sha": "mainsha"})
        pr = api.made("POST", "repos/o/r/pulls")
        self.assertEqual(len(pr), 1)
        self.assertEqual((pr[0][2]["head"], pr[0][2]["base"]), ("batch/5-a", "rc/2026-12-10"))
        self.assertEqual(api.made("POST", "repos/o/r/issues/77/labels")[0][2], {"labels": ["merge:ready"]})
        res = {b: r for b, r, _ in rows}
        self.assertEqual(res["batch/6-b"], "not ready")
        self.assertEqual(res["batch/zzz"], "skipped")

    def test_idempotent_existing_rc_and_pr(self):
        api = api_with(["batch/5-a"], {5: CLOSED}, rc_exists=True, open_prs=[{"number": 40}])
        _, rows = cut_rc.cut(api, "2026-12-10", workflows=WF, pr_input=PR_INPUT)
        self.assertEqual(api.made("POST", "repos/o/r/git/refs"), [])
        self.assertEqual(api.made("POST", "repos/o/r/pulls"), [])
        self.assertEqual(rows[1][:2], ("batch/5-a", "PR already open"))
        self.assertTrue(rows[1][2].startswith("#40;"), rows)
        self.assertEqual(rows[0][1], "branch exists")

    def test_batch_not_ahead_is_skipped(self):
        api = api_with(["batch/5-a"], {5: CLOSED}, ahead=0)
        _, rows = cut_rc.cut(api, "2026-12-10", workflows=WF, pr_input=PR_INPUT)
        self.assertEqual(api.made("POST", "repos/o/r/pulls"), [])
        self.assertEqual(rows[1][1], "skipped")

    def test_dry_run_changes_nothing(self):
        api = api_with(["batch/5-a"], {5: CLOSED})
        cut_rc.cut(api, "2026-12-10", dry_run=True, workflows=WF, pr_input=PR_INPUT)
        self.assertEqual([c for c in api.calls if c[0] != "GET"], [])

    def test_rc_branch_failure_is_an_error_exit(self):
        api = api_with([], {})
        api.routes.insert(0, ("GET", "repos/o/r/git/ref/heads/rc/", ApiError(500, "boom")))
        self.assertEqual(cut_rc.main(["--date", "2026-12-10", *CLI], api=api), 1)

    def test_pr_input_workflows_outside_check_workflows_is_refused(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(cut_rc.main(["--date", "2026-12-10", "--check-workflows", "a.yml",
                                          "--pr-input-workflows", "gate.yml"], api=api_with([], {})), 2)
        self.assertIn("check_workflows", err.getvalue())

    def test_bad_date(self):
        self.assertEqual(cut_rc.main(["--date", "tomorrow"], api=api_with([], {})), 2)

    def test_pr_error_for_one_batch_does_not_hide_others(self):
        api = api_with(["batch/5-a", "batch/6-b"], {5: CLOSED, 6: CLOSED})
        api.routes.insert(0, ("POST", "repos/o/r/pulls", ApiError(422, "no commits")))
        _, rows = cut_rc.cut(api, "2026-12-10", workflows=WF, pr_input=PR_INPUT)
        self.assertEqual([r for _, r, _ in rows][1:], ["ERROR", "ERROR"])
        self.assertEqual(cut_rc.main(["--date", "2026-12-10", *CLI], api=api), 1)

    DISP = "repos/o/r/actions/workflows/"

    def test_dispatches_the_configured_workflows_on_the_batch_head(self):
        api = api_with(["batch/5-a"], {5: CLOSED})
        _, rows = cut_rc.cut(api, "2026-12-10", workflows=WF, pr_input=PR_INPUT)
        d = api.made("POST", self.DISP)
        self.assertEqual([c[1] for c in d], [f"{self.DISP}{w}/dispatches" for w in
                                              ("checks.yml", "security.yml", "gate.yml")])
        self.assertEqual(d[0][2], {"ref": "batch/5-a"})
        self.assertEqual(d[1][2], {"ref": "batch/5-a"})
        self.assertEqual(d[2][2], {"ref": "batch/5-a", "inputs": {"pr": "77"}})
        self.assertEqual(rows[1][1], "PR opened")
        self.assertIn("gate.yml dispatched", rows[1][2])

    def test_dispatch_is_commented_on_the_pr(self):
        api = api_with(["batch/5-a"], {5: CLOSED})
        cut_rc.cut(api, "2026-12-10", workflows=WF, pr_input=PR_INPUT)
        c = api.made("POST", "repos/o/r/issues/77/comments")
        self.assertEqual(len(c), 1)
        for w in WF:
            self.assertIn(f"`{w}`: dispatched", c[0][2]["body"])

    def test_existing_run_on_the_head_sha_is_not_dispatched_again(self):
        api = api_with(["batch/5-a"], {5: CLOSED}, rc_exists=True, open_prs=[{"number": 40}])
        api.routes.insert(0, ("GET", self.DISP + "security.yml/runs", {"total_count": 1, "workflow_runs": [RUN]}))
        _, rows = cut_rc.cut(api, "2026-12-10", workflows=WF, pr_input=PR_INPUT)
        self.assertEqual([c[1].split("/")[-2] for c in api.made("POST", self.DISP)], ["checks.yml", "gate.yml"])
        self.assertIn("security.yml skipped", rows[1][2])
        self.assertIn("head_sha=" + "h" * 40, api.made("GET", self.DISP + "security.yml/runs")[0][1])

    def test_rerun_with_all_runs_present_does_nothing_and_stays_quiet(self):
        api = api_with(["batch/5-a"], {5: CLOSED}, rc_exists=True, open_prs=[{"number": 40}])
        api.routes.insert(0, ("GET", self.DISP, {"total_count": 2, "workflow_runs": [RUN, dict(RUN, display_title="merge gate #77")]}))
        _, rows = cut_rc.cut(api, "2026-12-10", workflows=WF, pr_input=PR_INPUT)
        self.assertEqual(api.made("POST", self.DISP), [])
        self.assertEqual(api.made("POST", "repos/o/r/issues/40/comments"), [])
        self.assertEqual(cut_rc.main(["--date", "2026-12-10", *CLI], api=api), 0)

    def test_failed_dispatch_is_reported_as_error_and_exit_1(self):
        api = api_with(["batch/5-a"], {5: CLOSED})
        api.routes.insert(0, ("POST", self.DISP + "security.yml", ApiError(422, "no workflow_dispatch trigger")))
        _, rows = cut_rc.cut(api, "2026-12-10", workflows=WF, pr_input=PR_INPUT)
        self.assertTrue(rows[1][1].startswith("ERROR"), rows)
        self.assertIn("security.yml FAILED", rows[1][2])
        self.assertEqual(len(api.made("POST", self.DISP)), 3)   # the others still went out
        body = api.made("POST", "repos/o/r/issues/77/comments")[0][2]["body"]
        self.assertIn("FAILED", body)
        self.assertIn("waits", body)
        api2 = api_with(["batch/5-a"], {5: CLOSED})
        api2.routes.insert(0, ("POST", self.DISP + "security.yml", ApiError(422, "x")))
        self.assertEqual(cut_rc.main(["--date", "2026-12-10", *CLI], api=api2), 1)

    def test_run_lookup_failure_counts_as_failed_dispatch(self):
        api = api_with(["batch/5-a"], {5: CLOSED})
        api.routes.insert(0, ("GET", self.DISP + "checks.yml/runs", ApiError(500, "x")))
        _, rows = cut_rc.cut(api, "2026-12-10", workflows=WF, pr_input=PR_INPUT)
        self.assertTrue(rows[1][1].startswith("ERROR"))
        self.assertNotIn("checks.yml/dispatches", [c[1] for c in api.made("POST", self.DISP)])

    def test_comment_failure_is_noted_but_not_an_error(self):
        api = api_with(["batch/5-a"], {5: CLOSED})
        api.routes.insert(0, ("POST", "repos/o/r/issues/77/comments", ApiError(403, "no")))
        _, rows = cut_rc.cut(api, "2026-12-10", workflows=WF, pr_input=PR_INPUT)
        self.assertEqual(rows[1][1], "PR opened")
        self.assertIn("comment not posted", rows[1][2])

    def test_dry_run_makes_no_dispatch_and_no_comment(self):
        api = api_with(["batch/5-a"], {5: CLOSED}, rc_exists=True, open_prs=[{"number": 40}])
        _, rows = cut_rc.cut(api, "2026-12-10", dry_run=True, workflows=WF, pr_input=PR_INPUT)
        self.assertEqual([c for c in api.calls if c[0] != "GET"], [])
        self.assertIn("would dispatch", rows[1][2])


if __name__ == "__main__":
    unittest.main()
