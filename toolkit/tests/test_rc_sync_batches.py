import unittest

from botvaerk_rc import gh_dispatch, sync_batches as sb

from .fake_gh import ApiError, FakeApi

WF = ("checks.yml", "security.yml", "gate.yml")
PR_INPUT = ("gate.yml",)

SHA = "m" * 40


def rc_pr(head="rc/2026-12-10", merge_sha=SHA, repo="o/r", base="main", merged=True):
    return {"number": 60, "merged_at": "x" if merged else None, "merge_commit_sha": merge_sha,
            "base": {"ref": base}, "head": {"ref": head, "sha": "r" * 40, "repo": {"full_name": repo}}}


def batch_pr(branch, sha, repo="o/r", merged=True):
    return {"number": 1, "merged_at": "x" if merged else None,
            "head": {"ref": branch, "sha": sha, "repo": {"full_name": repo}}}


def api_for(batch_refs, merged_prs, tips, ahead=None, mergeable=True, open_sync=None, issues=None):
    api = FakeApi()
    api.on("GET", f"repos/o/r/commits/{SHA}/pulls", [rc_pr()])
    api.on("GET", "repos/o/r/pulls?state=closed&base=rc/2026-12-10", merged_prs)
    for b, sha in tips.items():
        api.on("GET", f"repos/o/r/git/ref/heads/{b}", {"object": {"sha": sha}} if sha else ApiError(404, "x"))
    api.on("DELETE", "repos/o/r/git/refs/heads/", {})
    api.on("GET", "repos/o/r/git/matching-refs/heads/batch/", [{"ref": f"refs/heads/{b}"} for b in batch_refs])
    api.on("GET", "repos/o/r/compare/", {"ahead_by": 2 if ahead is None else ahead})
    api.on("GET", "repos/o/r/pulls?state=open", open_sync or [])
    api.on("POST", "repos/o/r/pulls", {"number": 70})
    api.on("GET", "repos/o/r/pulls/70", {"mergeable": mergeable, "head": {"ref": "main", "sha": "m" * 40}})
    api.on("GET", "repos/o/r/actions/workflows/", {"total_count": 0, "workflow_runs": []})
    api.on("POST", "repos/o/r/issues/70/comments", {})
    api.on("POST", "repos/o/r/issues/70/labels", {})
    api.on("GET", "repos/o/r/issues?state=open", issues or [])
    api.on("POST", "repos/o/r/issues", {"number": 99})
    api.on("POST", "repos/o/r/actions/workflows/", {})
    return api


class SyncBatchesTest(unittest.TestCase):
    def test_non_rc_push_does_nothing(self):
        for pulls in ([], [rc_pr(head="claude/feat-1-x")], [rc_pr(head="rc/2026-12-10", merge_sha="other")],
                      [rc_pr(repo="evil/r")], [rc_pr(base="release")], [rc_pr(merged=False)], [rc_pr(head="rc/x")]):
            api = FakeApi().on("GET", f"repos/o/r/commits/{SHA}/pulls", pulls)
            code, rows = sb.sync(api, SHA, workflows=WF, pr_input=PR_INPUT)
            self.assertEqual(code, 0)
            self.assertEqual([c for c in api.calls if c[0] != "GET"], [], pulls)

    def test_lookup_error_fails_closed(self):
        api = FakeApi().on("GET", "repos/o/r/commits/", ApiError(502, "x"))
        code, rows = sb.sync(api, SHA, workflows=WF, pr_input=PR_INPUT)
        self.assertEqual(code, 1)
        self.assertEqual([c for c in api.calls if c[0] != "GET"], [])

    def test_merged_batches_deleted_remaining_synced(self):
        api = api_for(["batch/5-a", "batch/6-b"], [batch_pr("batch/5-a", "s5")],
                      {"batch/5-a": "s5", "rc/2026-12-10": "r" * 40})
        code, rows = sb.sync(api, SHA, workflows=WF, pr_input=PR_INPUT)
        self.assertEqual(code, 0, rows)
        deleted = [c[1] for c in api.made("DELETE", "repos/o/r/git/refs/heads/")]
        self.assertEqual(deleted, ["repos/o/r/git/refs/heads/batch/5-a", "repos/o/r/git/refs/heads/rc/2026-12-10"])
        pr = api.made("POST", "repos/o/r/pulls")
        self.assertEqual(len(pr), 1)
        self.assertEqual((pr[0][2]["head"], pr[0][2]["base"]), ("main", "batch/6-b"))
        self.assertEqual(api.made("POST", "repos/o/r/issues/70/labels")[0][2], {"labels": ["merge:ready"]})
        d = api.made("POST", "repos/o/r/actions/workflows/")
        self.assertEqual([c[1].split("/")[-2] for c in d], ["checks.yml", "security.yml", "gate.yml"])
        self.assertEqual([c[2] for c in d], [{"ref": "main"}, {"ref": "main"},
                                             {"ref": "main", "inputs": {"pr": "70"}}])
        self.assertEqual(api.made("POST", "repos/o/r/actions/workflows/post-merge.yml"), [])
        self.assertEqual(len(api.made("POST", "repos/o/r/issues/70/comments")), 1)

    def test_existing_run_is_not_dispatched_again(self):
        api = api_for(["batch/6-b"], [], {"rc/2026-12-10": "r" * 40}, open_sync=[{"number": 70}])
        api.routes.insert(0, ("GET", "repos/o/r/actions/workflows/", {"total_count": 1, "workflow_runs": [{"event": "pull_request", "head_sha": "m" * 40, "head_branch": "main", "display_title": "gate #70"}]}))
        code, rows = sb.sync(api, SHA, workflows=WF, pr_input=PR_INPUT)
        self.assertEqual(code, 0)
        self.assertEqual(api.made("POST", "repos/o/r/actions/workflows/"), [])
        self.assertEqual(api.made("POST", "repos/o/r/issues/70/comments"), [])

    def test_two_sync_prs_with_the_same_head_sha_both_get_merge_gate(self):
        # main is the head of both sync PRs: pr-checks/security runs exist (same sha), but the gate ran only for #70
        api = api_for(["batch/6-b"], [], {"rc/2026-12-10": "r" * 40})
        runs = [{"event": "workflow_dispatch", "head_sha": "m" * 40, "head_branch": "main", "display_title": t}
                for t in ("gate #70",)]
        def by_wf(path, body):
            return {"workflow_runs": runs if "gate.yml" in path else [dict(runs[0], display_title="x")]}
        api.routes.insert(0, ("GET", "repos/o/r/actions/workflows/", by_wf))
        api.routes.insert(0, ("GET", "repos/o/r/pulls/71", {"mergeable": True, "head": {"ref": "main", "sha": "m" * 40}}))
        self.assertTrue(gh_dispatch.has_run(api, "gate.yml", "m" * 40, "main", 70))
        self.assertFalse(gh_dispatch.has_run(api, "gate.yml", "m" * 40, "main", 71))
        self.assertTrue(gh_dispatch.has_run(api, "security.yml", "m" * 40, "main"))

    def test_schedule_and_other_branch_runs_are_not_counted(self):
        base = {"event": "workflow_dispatch", "head_sha": "m" * 40, "head_branch": "main", "display_title": "t"}
        for bad in (dict(base, event="schedule"), dict(base, event="push"), dict(base, head_branch="other"),
                    dict(base, head_sha="z" * 40)):
            api = FakeApi().on("GET", "repos/o/r/actions/workflows/", {"total_count": 1, "workflow_runs": [bad]})
            self.assertFalse(gh_dispatch.has_run(api, "security.yml", "m" * 40, "main"), bad)
        api = FakeApi().on("GET", "repos/o/r/actions/workflows/", {"workflow_runs": [dict(base, conclusion="failure")]})
        self.assertTrue(gh_dispatch.has_run(api, "security.yml", "m" * 40, "main"))   # a failed run still counts
        self.assertIn("branch=main", api.calls[0][1])

    def test_pr_number_matches_exactly(self):
        def hr(title, pr):
            run = {"event": "pull_request", "head_sha": "m" * 40, "head_branch": "main", "display_title": title}
            api = FakeApi().on("GET", "repos/o/r/actions/workflows/", {"workflow_runs": [run]})
            return gh_dispatch.has_run(api, "gate.yml", "m" * 40, "main", pr)
        self.assertFalse(hr("gate #123", 12))
        self.assertFalse(hr("gate #12", 123))
        self.assertTrue(hr("gate #12", 12))
        self.assertTrue(hr("gate #12 (retry)", 12))

    def test_failed_dispatch_is_an_error(self):
        api = api_for(["batch/6-b"], [], {"rc/2026-12-10": "r" * 40})
        api.routes.insert(0, ("POST", "repos/o/r/actions/workflows/gate.yml", ApiError(404, "no such workflow")))
        code, rows = sb.sync(api, SHA, workflows=WF, pr_input=PR_INPUT)
        self.assertEqual(code, 1)
        self.assertTrue(rows[-1][1].startswith("ERROR"), rows)
        self.assertIn("gate.yml FAILED", rows[-1][1])
        self.assertIn("FAILED", api.made("POST", "repos/o/r/issues/70/comments")[0][2]["body"])

    def test_batch_with_new_commits_is_kept_and_synced(self):
        api = api_for(["batch/5-a"], [batch_pr("batch/5-a", "s5")], {"batch/5-a": "newer", "rc/2026-12-10": "r" * 40})
        code, rows = sb.sync(api, SHA, workflows=WF, pr_input=PR_INPUT)
        self.assertNotIn("repos/o/r/git/refs/heads/batch/5-a", [c[1] for c in api.made("DELETE", "repos/o/r/")])
        self.assertTrue(api.made("POST", "repos/o/r/pulls"))
        self.assertTrue(any("kept" in r for _, r in rows))

    def test_never_force_or_rebase(self):
        api = api_for(["batch/6-b"], [], {"rc/2026-12-10": "r" * 40})
        sb.sync(api, SHA, workflows=WF, pr_input=PR_INPUT)
        for _, _, body in api.calls:
            self.assertNotIn("force", body if isinstance(body, dict) else {})
        self.assertEqual(api.made("PUT", "repos/o/r/"), [])
        self.assertEqual(api.made("PATCH", "repos/o/r/git/"), [])

    def test_conflict_opens_issue_for_outcome_and_no_label(self):
        api = api_for(["batch/6-b"], [], {"rc/2026-12-10": "r" * 40}, mergeable=False)
        code, rows = sb.sync(api, SHA, workflows=WF, pr_input=PR_INPUT)
        self.assertEqual(code, 0)
        self.assertEqual(api.made("POST", "repos/o/r/issues/70/labels"), [])
        self.assertEqual(api.made("POST", "repos/o/r/actions/workflows/"), [])
        issue = api.made("POST", "repos/o/r/issues")[0][2]
        self.assertIn("batch/6-b", issue["title"])
        self.assertIn("Outcome issue: #6", issue["body"])
        self.assertTrue(any("CONFLICT" in r for _, r in rows))

    def test_conflict_issue_not_duplicated(self):
        api = api_for(["batch/6-b"], [], {"rc/2026-12-10": "r" * 40}, mergeable=False,
                      issues=[{"number": 5, "title": "Merge conflict: main into batch/6-b"}])
        sb.sync(api, SHA, workflows=WF, pr_input=PR_INPUT)
        self.assertEqual(api.made("POST", "repos/o/r/issues"), [])

    def test_up_to_date_batch_gets_no_pr(self):
        api = api_for(["batch/6-b"], [], {"rc/2026-12-10": "r" * 40}, ahead=0)
        sb.sync(api, SHA, workflows=WF, pr_input=PR_INPUT)
        self.assertEqual(api.made("POST", "repos/o/r/pulls"), [])

    def test_existing_sync_pr_is_reused(self):
        api = api_for(["batch/6-b"], [], {"rc/2026-12-10": "r" * 40}, open_sync=[{"number": 70}])
        sb.sync(api, SHA, workflows=WF, pr_input=PR_INPUT)
        self.assertEqual(api.made("POST", "repos/o/r/pulls"), [])
        self.assertTrue(api.made("POST", "repos/o/r/issues/70/labels"))

    def test_dry_run_changes_nothing(self):
        api = api_for(["batch/5-a", "batch/6-b"], [batch_pr("batch/5-a", "s5")],
                      {"batch/5-a": "s5", "rc/2026-12-10": "r" * 40})
        sb.sync(api, SHA, dry_run=True, workflows=WF, pr_input=PR_INPUT)
        self.assertEqual([c for c in api.calls if c[0] != "GET"], [])

    def test_error_on_one_batch_is_exit_1(self):
        api = api_for(["batch/6-b"], [], {"rc/2026-12-10": "r" * 40})
        api.routes.insert(0, ("GET", "repos/o/r/compare/", ApiError(500, "x")))
        self.assertEqual(sb.sync(api, SHA, workflows=WF, pr_input=PR_INPUT)[0], 1)

    def test_other_repo_batch_pr_ignored(self):
        api = api_for([], [batch_pr("batch/5-a", "s5", repo="evil/r")], {"rc/2026-12-10": "r" * 40})
        self.assertEqual(sb.merged_batches(api, "rc/2026-12-10"), [])


if __name__ == "__main__":
    unittest.main()
