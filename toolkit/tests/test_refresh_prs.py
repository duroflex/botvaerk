"""Tests for botvaerk_refresh_prs with a fake GitHub. Run: python3 -m unittest discover -s toolkit/tests -t toolkit"""
import io
import json
import unittest
from contextlib import redirect_stdout
from unittest import mock

import botvaerk_merge_bot as mb
import botvaerk_refresh_prs as rf

REPO = "o/r"


def make_pr(n, base="main", sha=None, ref=None, draft=False, repo=REPO, labels=()):
    return {"number": n, "draft": draft, "labels": [{"name": x} for x in labels],
            "base": {"ref": base}, "head": {"sha": sha or f"sha{n}", "ref": ref or f"claude/feat-{n}-x",
                                            "repo": {"full_name": repo}}}


class FakeApi:
    """GitHub in a dict. update-branch moves the head sha (after `lag` polls); dispatch records the run and judges it."""

    def __init__(self, prs, behind=None, update_errors=None, lag=0, dry_run=False, judge=None):
        self.repo, self.dry_run = REPO, dry_run
        self.prs = {p["number"]: p for p in prs}
        self.behind = behind if behind is not None else {p["number"]: 1 for p in prs}
        self.update_errors = update_errors or {}
        self.lag, self.polls = lag, {}
        self.writes, self.runs, self.judge, self.old_runs = [], [], judge, {}
        self.comments = {}

    def paged(self, path, key=None):
        if "/issues/" in path and path.endswith("/comments"):
            return self.comments.get(int(path.split("/issues/")[1].split("/")[0]), [])
        if "/actions/runs?head_sha=" in path:
            sha = rf.urllib.parse.unquote(path.split("head_sha=")[1])
            return [{"path": f".github/workflows/{r['workflow']}"} for r in self.runs if r["sha"] == sha] + self.old_runs.get(sha, [])
        assert path.startswith(f"/repos/{REPO}/pulls?state=open&base="), path
        base = rf.urllib.parse.unquote(path.split("base=")[1])
        return [p for p in self.prs.values() if p["base"]["ref"] == base]

    def get(self, path):
        if "/compare/" in path:
            n = int(rf.urllib.parse.unquote(path.split("...")[1])[3:])
            return {"behind_by": self.behind[n]}
        if "/branches/" in path:
            return {"commit": {"sha": "b" * 40}}
        n = int(path.rsplit("/", 1)[1])
        p = self.prs[n]
        if getattr(self, "pending", {}).get(n) is not None:
            self.polls[n] = self.polls.get(n, 0) + 1
            if self.polls[n] > self.lag:
                p["head"]["sha"] = self.pending.pop(n)
        return p

    def request(self, method, path, body=None):
        assert not self.dry_run
        self.writes.append((method, path, body))
        if method == "PUT" and path.endswith("/update-branch"):
            n = int(path.split("/")[-2])
            if n in self.update_errors:
                raise self.update_errors[n]
            assert body == {"expected_head_sha": self.prs[n]["head"]["sha"]}
            self.pending = getattr(self, "pending", {})
            self.pending[n] = f"merged{n}"
            return {}
        if method == "POST" and "/dispatches" in path:
            wf = rf.urllib.parse.unquote(path.split("/workflows/")[1].split("/")[0])
            n = next(k for k, p in self.prs.items() if p["head"]["ref"] == body["ref"])
            self.runs.append({"workflow": wf, "ref": body["ref"], "sha": self.prs[n]["head"]["sha"],
                              "conclusion": self.judge(self.prs[n]) if self.judge else "success"})
        if method == "DELETE":
            n = int(path.split("/issues/")[1].split("/")[0])
            self.prs[n]["labels"] = []
        return {}


CFG = {"dispatch_workflows": ["repo-checks.yml"], "max_prs": 20, "sleep": lambda s: None, "update_branch": True}  # bot-merge mode


def go(api, cfg=None, branch="main"):
    return {r["pr"]: r for r in rf.run(api, branch, cfg or CFG)}


class Refresh(unittest.TestCase):
    def test_clean_update_then_dispatch_on_new_head(self):
        api = FakeApi([make_pr(5)])
        r = go(api)[5]
        self.assertEqual(r["decision"], "updated")
        self.assertEqual(api.runs, [{"workflow": "repo-checks.yml", "ref": "claude/feat-5-x", "sha": "merged5",
                                     "conclusion": "success"}])
        self.assertEqual([w[0] for w in api.writes], ["PUT", "POST"])

    def test_waits_for_the_merge_commit(self):
        api = FakeApi([make_pr(5)], lag=3)
        self.assertEqual(go(api)[5]["decision"], "updated")
        self.assertEqual(api.runs[0]["sha"], "merged5")

    def test_head_never_moves_is_an_error(self):
        api = FakeApi([make_pr(5)], lag=99)
        self.assertEqual(go(api, dict(CFG))[5]["decision"], "error")
        self.assertEqual(api.runs, [])

    def test_not_behind_but_checks_never_started_redispatches(self):
        api = FakeApi([make_pr(5)], behind={5: 0})
        self.assertEqual(go(api)[5]["decision"], "redispatched")
        self.assertEqual([w[0] for w in api.writes], ["POST"])
        self.assertEqual(api.runs[0]["ref"], "claude/feat-5-x")

    def test_not_behind_sends_nothing(self):
        api = FakeApi([make_pr(5)], behind={5: 0})
        api.old_runs["sha5"] = [{"path": ".github/workflows/repo-checks.yml"}]
        self.assertEqual(go(api)[5]["decision"], "up-to-date")
        self.assertEqual(api.writes, [])

    def test_comment_before_label(self):
        err = mb.ApiError(422, "merge conflict")
        api = FakeApi([make_pr(5)], update_errors={5: err})
        go(api)
        kinds = [w[1].rsplit("/", 1)[1] for w in api.writes if w[0] == "POST"]
        self.assertEqual(kinds, ["comments", "labels"])

    def test_skipped_prs_do_not_use_cap_slots(self):
        api = FakeApi([make_pr(1, draft=True), make_pr(2, repo="x/f"), make_pr(3), make_pr(4)])
        out = go(api, dict(CFG, max_prs=1))
        self.assertEqual([out[n]["decision"] for n in (1, 2, 3, 4)], ["skip", "skip", "updated", "skip"])
        self.assertIn("max_prs", out[4]["reasons"][0])

    def test_conflict_labels_and_comments_once(self):
        err = mb.ApiError(422, "merge conflict between base and head")
        api = FakeApi([make_pr(5)], update_errors={5: err})
        self.assertEqual(go(api)[5]["decision"], "conflict")
        methods = [(w[0], w[1].split("/r/")[1]) for w in api.writes]
        self.assertIn(("POST", "issues/5/labels"), methods)
        comment = next(w for w in api.writes if w[1].endswith("/comments"))[2]["body"]
        self.assertIn("bbbbbbbbbbbb", comment)
        self.assertIn("needs:base-merge", comment)
        self.assertEqual(api.runs, [])
        # second push: already labelled, no second comment
        api2 = FakeApi([make_pr(5, labels=["needs:base-merge"])], update_errors={5: err})
        self.assertEqual(go(api2)[5]["decision"], "conflict")
        self.assertEqual([w for w in api2.writes if "comments" in w[1] or "labels" in w[1]], [])

    def test_workflow_file_change_is_handled_like_a_conflict(self):
        err = mb.ApiError(403, "refusing to allow a GitHub App to create or update workflow without workflows permission")
        api = FakeApi([make_pr(5)], update_errors={5: err})
        self.assertEqual(go(api)[5]["decision"], "conflict")

    def test_other_api_error_is_an_error_and_isolated(self):
        api = FakeApi([make_pr(5), make_pr(6)], update_errors={5: mb.ApiError(500, "boom")})
        out = go(api)
        self.assertEqual((out[5]["decision"], out[6]["decision"]), ("error", "updated"))

    def test_expected_head_sha_race_is_skipped_not_labelled(self):
        api = FakeApi([make_pr(5)], update_errors={5: mb.ApiError(422, "expected head sha didn't match current head ref")})
        self.assertEqual(go(api)[5]["decision"], "raced")
        self.assertEqual([w[0] for w in api.writes], ["PUT"])

    def test_clean_update_clears_old_conflict_label(self):
        api = FakeApi([make_pr(5, labels=["needs:base-merge"])])
        self.assertEqual(go(api)[5]["decision"], "updated")
        self.assertIn("DELETE", [w[0] for w in api.writes])

    def test_skips_draft_fork_and_main_head(self):
        api = FakeApi([make_pr(1, draft=True), make_pr(2, repo="x/fork"), make_pr(3, ref="main"), make_pr(4)])
        out = go(api)
        self.assertEqual([out[n]["decision"] for n in (1, 2, 3, 4)], ["skip", "skip", "skip", "updated"])
        self.assertEqual(len(api.runs), 1)

    def test_only_prs_on_the_pushed_branch(self):
        api = FakeApi([make_pr(1, base="main"), make_pr(2, base="batch/x")])
        self.assertEqual(list(go(api, branch="batch/x")), [2])

    def test_max_prs_cap_lowest_first(self):
        api = FakeApi([make_pr(n) for n in (9, 3, 7)])
        out = go(api, dict(CFG, max_prs=2))
        self.assertEqual([out[n]["decision"] for n in (3, 7, 9)], ["updated", "updated", "skip"])
        self.assertIn("max_prs", out[9]["reasons"][0])

    def test_dry_run_sends_nothing(self):
        api = FakeApi([make_pr(5)], dry_run=True)
        self.assertEqual(go(api)[5]["decision"], "would-update")

    def test_dispatch_failure_is_reported(self):
        api = FakeApi([make_pr(5)])
        orig = api.request

        def req(m, p, b=None):
            if "/dispatches" in p:
                raise mb.ApiError(422, "Workflow does not have 'workflow_dispatch' trigger")
            return orig(m, p, b)
        api.request = req
        out = go(api)[5]
        self.assertEqual(out["decision"], "error")
        self.assertIn("repo-checks.yml", out["reasons"][0])

    def test_regression_pr122_breaks_open_114(self):
        """PR 122 merged a check without an owner into main while #114 (every check needs an owner) was open.
        The PR branch alone is green; only the merged head (base + PR) is red. After the base push the open PR must
        be updated and its checks dispatched on the merged head, where the owner rule now fails."""
        base = {"checks": ["a", "new-from-122"]}       # main after PR 122
        pr_owners = {"a"}                              # #114 knows owners only for what existed before
        merged = {}

        def judge(pr):  # repo checks on the sha the dispatch ran on
            if pr["head"]["sha"].startswith("merged"):
                merged.update(owners=pr_owners, checks=base["checks"])
            missing = [c for c in merged.get("checks", []) if c not in merged.get("owners", pr_owners)]
            return "failure" if missing else "success"
        api = FakeApi([make_pr(114, ref="claude/feat-110-check-owner")], judge=judge)
        self.assertEqual(judge(api.prs[114]), "success")  # before the refresh nothing shows red
        r = go(api)[114]
        self.assertEqual(r["decision"], "updated")
        self.assertEqual(len(api.runs), 1)
        self.assertEqual((api.runs[0]["ref"], api.runs[0]["sha"]), ("claude/feat-110-check-owner", "merged114"))
        self.assertEqual(api.runs[0]["conclusion"], "failure")


NOTIFY = dict(CFG, update_branch=False)


class NotifyOwner(unittest.TestCase):
    """Rule (#137): the bot never pushes to a PR branch by default; a bot commit makes pull_request checks wait for approval."""

    def test_default_never_calls_update_branch_or_dispatch(self):
        api = FakeApi([make_pr(5)])
        r = go(api, NOTIFY)[5]
        self.assertEqual(r["decision"], "notify-owner")
        self.assertFalse([w for w in api.writes if w[0] == "PUT" or "/dispatches" in w[1]])
        self.assertEqual(api.runs, [])

    def test_comment_and_label_once_per_base_tip(self):
        api = FakeApi([make_pr(5)])
        go(api, NOTIFY)
        posts = [w for w in api.writes if w[0] == "POST"]
        self.assertEqual([w[1].rsplit("/", 1)[1] for w in posts], ["labels", "comments"])
        body = posts[1][2]["body"]
        self.assertIn("<!-- refresh-base:" + "b" * 40 + " -->", body)
        self.assertIn("merge", body)
        api.comments[5] = [{"body": body}]  # next push, same base tip: nothing new
        api.prs[5]["labels"] = [{"name": "needs:base-merge"}]
        api.writes.clear()
        self.assertEqual(go(api, NOTIFY)[5]["decision"], "notified")
        self.assertEqual(api.writes, [])

    def test_label_restored_when_marker_exists_and_label_removed(self):
        api = FakeApi([make_pr(5)])
        api.comments[5] = [{"body": "<!-- refresh-base:" + "b" * 40 + " --> x"}]
        self.assertEqual(go(api, NOTIFY)[5]["decision"], "notified")
        self.assertEqual([w[1].rsplit("/", 1)[1] for w in api.writes], ["labels"])

    def test_up_to_date_with_label_clears_it(self):
        api = FakeApi([make_pr(5, labels=["needs:base-merge"])], behind={5: 0})
        self.assertEqual(go(api, NOTIFY)[5]["decision"], "up-to-date")
        self.assertEqual([w[0] for w in api.writes], ["DELETE"])

    def test_up_to_date_sends_nothing_and_heals_nothing(self):
        api = FakeApi([make_pr(5)], behind={5: 0})
        self.assertEqual(go(api, NOTIFY)[5]["decision"], "up-to-date")
        self.assertEqual(api.writes, [])

    def test_workflow_and_script_default_to_no_bot_push(self):
        import os
        wf = open(os.path.join(os.path.dirname(__file__), "..", "..", ".github", "workflows", "refresh-open-prs.yml"),
                  encoding="utf-8").read()
        block = wf[wf.index("      update_branch:"):wf.index("      max_prs:")]
        self.assertIn('default: "false"', block)
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": REPO, "GITHUB_REF_NAME": "main"}, clear=True), \
                redirect_stdout(io.StringIO()), mock.patch.object(rf, "run", return_value=[]) as r:
            rf.main([])
        self.assertFalse(r.call_args[0][2]["update_branch"])
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": REPO, "GITHUB_REF_NAME": "main",
                                            "INPUT_UPDATE_BRANCH": "true"}, clear=True), \
                redirect_stdout(io.StringIO()), mock.patch.object(rf, "run", return_value=[]) as r:
            rf.main([])
        self.assertTrue(r.call_args[0][2]["update_branch"])


class Main(unittest.TestCase):
    def run_main(self, argv, env):
        out = io.StringIO()
        with mock.patch.dict("os.environ", env, clear=True), redirect_stdout(out), \
                mock.patch.object(rf, "run", return_value=[{"pr": 1, "decision": "updated", "reasons": []}]) as r:
            code = rf.main(argv)
        return code, r

    def test_env_inputs_and_cfg(self):
        code, r = self.run_main([], {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": REPO, "INPUT_BRANCH": "batch/x",
                                     "INPUT_DISPATCH_WORKFLOWS": "a.yml\nb.yml", "INPUT_MAX_PRS": "5"})
        self.assertEqual(code, 0)
        self.assertEqual(r.call_args[0][1:], ("batch/x", {"dispatch_workflows": ["a.yml", "b.yml"], "max_prs": 5, "update_branch": False}))

    def test_bad_max_and_missing_env_exit_2(self):
        base = {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": REPO, "GITHUB_REF_NAME": "main"}
        self.assertEqual(self.run_main(["--max-prs", "0"], base)[0], 2)
        self.assertEqual(self.run_main([], {})[0], 2)

    def test_error_result_exits_1(self):
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": REPO, "GITHUB_REF_NAME": "main"},
                             clear=True), redirect_stdout(io.StringIO()), \
                mock.patch.object(rf, "run", return_value=[{"pr": 1, "decision": "error", "reasons": ["x"]}]):
            self.assertEqual(rf.main([]), 1)


if __name__ == "__main__":
    unittest.main()
