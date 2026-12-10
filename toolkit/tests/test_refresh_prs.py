"""Tests for botvaerk_refresh_prs with a fake GitHub. Run: python3 -m unittest discover -s toolkit/tests -t toolkit"""
import io
import json
import os
import re
import unittest
from contextlib import redirect_stdout
from unittest import mock

import botvaerk_merge_bot as mb
import botvaerk_refresh_prs as rf

REPO = "o/r"


def make_pr(n, base="main", sha=None, ref=None, draft=False, repo=REPO, labels=()):
    return {"number": n, "node_id": f"PR_{n}", "draft": draft, "labels": [{"name": x} for x in labels],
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
        self.comments, self.drafted, self.graphql_error = {}, [], False

    def paged(self, path, key=None):
        if "/issues/" in path and path.endswith("/comments"):
            return self.comments.get(int(path.split("/issues/")[1].split("/")[0]), [])
        if path.endswith("/files"):
            return getattr(self, "files", [{"filename": "a.py", "additions": 50, "deletions": 0}])
        if "/actions/runs?head_sha=" in path:
            sha = rf.urllib.parse.unquote(path.split("head_sha=")[1])
            return [{"path": f".github/workflows/{r['workflow']}"} for r in self.runs if r["sha"] == sha] + self.old_runs.get(sha, [])
        if path == f"/repos/{REPO}/pulls?state=open":
            return list(self.prs.values())
        if "/issues/" in path and path.endswith("/comments"):
            return self.comments.get(int(path.split("/issues/")[1].split("/")[0]), [])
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
        if "mergeable" in p and not getattr(self, "pending", {}):
            return p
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
        if path == "/graphql":
            n = int(body["variables"]["id"][3:])
            if self.graphql_error:
                return {"errors": [{"message": "Resource not accessible by integration"}]}
            self.prs[n]["draft"] = True
            self.drafted.append(n)
            return {"data": {"convertPullRequestToDraft": {"pullRequest": {"isDraft": True}}}}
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
        kinds = [w[1].rsplit("/", 1)[1] for w in api.writes if w[0] == "POST"]  # draft first, then the reason
        self.assertEqual(kinds, ["labels", "graphql", "comments"])

    def test_skipped_prs_do_not_use_cap_slots(self):
        api = FakeApi([make_pr(1, draft=True), make_pr(2, repo="x/f"), make_pr(3), make_pr(4)])
        out = go(api, dict(CFG, max_prs=1))
        self.assertEqual([out[n]["decision"] for n in (1, 2, 3, 4)], ["skip", "skip", "updated", "skip"])
        self.assertIn("max_prs", out[4]["reasons"][0])

    def test_conflict_labels_and_comments_once(self):
        err = mb.ApiError(422, "merge conflict between base and head")
        api = FakeApi([make_pr(5)], update_errors={5: err})
        self.assertEqual(go(api)[5]["decision"], "conflict")
        methods = [(w[0], w[1].split("/r/")[-1]) for w in api.writes]
        self.assertIn(("POST", "issues/5/labels"), methods)
        comment = next(w for w in api.writes if w[1].endswith("/comments"))[2]["body"]
        self.assertIn("bbbbbbbbbbbb", comment)
        self.assertIn("needs:base-merge", comment)
        self.assertEqual(api.drafted, [5])  # Ready means ready: a conflicting PR goes to draft
        self.assertEqual(api.runs, [])
        # next push: it is a draft now, so nothing more is sent
        self.assertEqual(go(api)[5]["decision"], "skip")
        self.assertEqual(len([w for w in api.writes if w[1].endswith("/comments")]), 1)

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


def wrun(i, conclusion="success", status="completed", name="repo checks", wf=1, pr=5, ref="claude/feat-5-x", event="pull_request"):
    return {"id": i, "workflow_id": wf, "run_number": i, "created_at": f"2026-01-01T00:00:{i:02d}Z", "status": status,
            "conclusion": conclusion, "name": name, "event": event, "pull_requests": [{"number": pr}], "head_branch": ref,
            "head_repository": {"full_name": REPO}, "actor": {"login": "github-actions[bot]"},
            "triggering_actor": {"login": "github-actions[bot]"}}


QA_PASS = {"body": "### Gate: Validate \u2192 Deliver  (#5)\nVerdict: PASS\nChecked by: qa  (author was: developer)\n"}
QA_FAIL = {"body": "### Gate: Validate \u2192 Deliver  (#5)\nVerdict: FAIL\nChecked by: qa  (author was: developer)\n"}
EVENT = {"workflow_run": {"head_sha": "sha5"}}


class Guard(unittest.TestCase):
    """Ready means ready (#134): a non-draft PR that is red, conflicting or without QA PASS goes back to draft."""

    def api(self, runs=(), pr=None, comments=None):
        api = FakeApi([pr or make_pr(5)])
        api.prs[5].setdefault("mergeable", True)
        api.old_runs["sha5"] = list(runs)
        api.comments[5] = comments or []
        return api

    def judge(self, api, qa=()):
        return rf.guard(api, EVENT, {"qa_gates": list(qa), "sleep": lambda s: None})[0]

    def test_red_run_drafts_with_reason(self):
        api = self.api([wrun(1, "failure")])
        r = self.judge(api)
        self.assertEqual(r["decision"], "drafted")
        self.assertIn("repo checks", r["reasons"][0])
        self.assertEqual(api.drafted, [5])
        self.assertIn("converted to draft", [w for w in api.writes if w[1].endswith("/comments")][0][2]["body"])

    def test_workflow_that_never_started_is_red(self):  # the PR 133 miss: a run with no jobs and conclusion failure
        self.assertEqual(self.judge(self.api([wrun(1, "startup_failure")]))["decision"], "drafted")

    def test_green_and_cancelled_stay_ready(self):
        api = self.api([wrun(1, "success"), wrun(2, "cancelled", wf=2, name="x")])
        self.assertEqual(self.judge(api)["decision"], "ok")
        self.assertEqual(api.drafted, [])

    def test_latest_run_wins_so_a_green_rerun_clears_red(self):
        self.assertEqual(self.judge(self.api([wrun(1, "failure"), wrun(2, "success")]))["decision"], "ok")

    def test_conflict_drafts(self):
        api = self.api([wrun(1)], pr=dict(make_pr(5), mergeable=False))
        self.assertEqual(self.judge(api)["decision"], "drafted")
        self.assertIn("conflicts", api.writes[-1][2]["body"])

    def test_qa_pass_stays_ready_missing_or_fail_drafts(self):
        self.assertEqual(self.judge(self.api([wrun(1)], comments=[QA_PASS]), qa=["validate\u2192deliver"])["decision"], "ok")
        self.assertEqual(self.judge(self.api([wrun(1)]), qa=["validate\u2192deliver"])["decision"], "drafted")
        self.assertEqual(self.judge(self.api([wrun(1)], comments=[QA_PASS, QA_FAIL]), qa=["validate\u2192deliver"])["decision"], "drafted")

    def test_trivial_self_check_is_measured_by_the_guard(self):
        mark = {"body": "QA: self-check (trivial)"}
        gates = ["validate\u2192deliver"]
        api = self.api([wrun(1)], comments=[mark])
        api.files = [{"filename": "README.md", "additions": 2, "deletions": 1}]
        self.assertEqual(self.judge(api, qa=gates)["decision"], "ok")
        api = self.api([wrun(1)], comments=[mark])  # default fixture diff is 50 lines: not trivial
        self.assertEqual(self.judge(api, qa=gates)["decision"], "drafted")
        api = self.api([wrun(1)], comments=[mark])
        api.files = [{"filename": "toolkit/x.py", "additions": 1, "deletions": 0}]
        self.assertEqual(self.judge(api, qa=gates)["decision"], "drafted")

    def test_trivial_guard_rename_and_binary_are_not_trivial(self):
        mark = {"body": "QA: self-check (trivial)"}
        gates = ["validate\u2192deliver"]
        api = self.api([wrun(1)], comments=[mark])
        api.files = [{"filename": "docs/ci.yml", "previous_filename": ".github/workflows/ci.yml", "additions": 0, "deletions": 0}]
        self.assertEqual(self.judge(api, qa=gates)["decision"], "drafted")
        api = self.api([wrun(1)], comments=[mark])
        api.files = [{"filename": "logo.png", "additions": 0, "deletions": 0}]
        self.assertEqual(self.judge(api, qa=gates)["decision"], "drafted")

    def test_guard_protected_paths_come_from_the_project(self):
        mark = {"body": "QA: self-check (trivial)"}
        api = self.api([wrun(1)], comments=[mark])
        api.files = [{"filename": "scripts/x.py", "additions": 1, "deletions": 0}]
        cfg = {"qa_gates": ["validate\u2192deliver"], "protected_paths": ["scripts/*"], "sleep": lambda s: None}
        self.assertEqual(rf.guard(api, EVENT, cfg)[0]["decision"], "drafted")

    def test_no_qa_required_when_gates_empty(self):
        self.assertEqual(self.judge(self.api([wrun(1)]))["decision"], "ok")

    def test_skips_draft_fork_and_other_heads(self):
        self.assertEqual(self.judge(self.api([wrun(1, "failure")], pr=make_pr(5, draft=True)))["decision"], "skip")
        self.assertEqual(self.judge(self.api([wrun(1, "failure")], pr=make_pr(5, repo="x/f")))["decision"], "skip")
        api = self.api()
        r = rf.guard(api, {"workflow_run": {"head_sha": "other"}}, {"qa_gates": []})[0]
        self.assertEqual(r["decision"], "skip")

    def test_graphql_error_is_an_error_not_a_comment(self):  # GraphQL answers HTTP 200 with errors
        api = self.api([wrun(1, "failure")])
        api.graphql_error = True
        r = self.judge_raw(api)
        self.assertEqual(r["decision"], "error")
        self.assertFalse([w for w in api.writes if w[1].endswith("/comments")])

    def judge_raw(self, api):
        return rf.guard(api, EVENT, {"qa_gates": [], "sleep": lambda s: None})[0]

    def test_mergeable_unknown_polls_then_decides(self):
        api = self.api([wrun(1)], pr=dict(make_pr(5), mergeable=None))
        seq = iter([None, None, False])
        orig = api.get

        def get(path):
            r = orig(path)
            if path.endswith("/pulls/5"):
                return dict(r, mergeable=next(seq))
            return r
        api.get = get
        self.assertEqual(self.judge_raw(api)["decision"], "drafted")

    def test_red_pull_request_run_is_not_hidden_by_green_dispatch_run(self):
        api = self.api([wrun(1, "failure"), wrun(2, "success", event="workflow_dispatch")])
        self.assertEqual(self.judge_raw(api)["decision"], "drafted")

    def test_ignored_workflow_does_not_draft(self):
        api = self.api([wrun(1, "failure", name="merge gate")])
        r = rf.guard(api, EVENT, {"qa_gates": [], "ignore_workflows": ["merge gate"], "sleep": lambda s: None})[0]
        self.assertEqual(r["decision"], "ok")

    def test_pull_request_event_uses_the_pr_head(self):  # marked ready again or pushed: judged at once
        api = self.api([wrun(1, "failure")])
        r = rf.guard(api, {"pull_request": {"head": {"sha": "sha5"}}}, {"qa_gates": [], "sleep": lambda s: None})[0]
        self.assertEqual((r["decision"], api.drafted), ("drafted", [5]))

    def test_ready_pr_with_label_gets_it_cleared_when_clean(self):
        api = self.api([wrun(1)], pr=make_pr(5, labels=["needs:base-merge"]))
        self.assertEqual(self.judge_raw(api)["decision"], "ok")
        self.assertIn("DELETE", [w[0] for w in api.writes])

    def test_dry_run_drafts_nothing(self):
        api = self.api([wrun(1, "failure")])
        api.dry_run = True
        self.assertEqual(self.judge(api)["decision"], "drafted")
        self.assertEqual(api.writes, [])


class Regression93(unittest.TestCase):
    def test_default_mode_drafts_a_conflicting_behind_pr_without_pushing(self):
        """In the default (no bot push) mode the conflict is read from GitHub's mergeable flag."""
        api = FakeApi([dict(make_pr(93, ref="claude/feat-93-child"), mergeable=False)])
        r = go(api, dict(CFG, update_branch=False))[93]
        self.assertEqual(r["decision"], "conflict")
        self.assertEqual(api.drafted, [93])
        self.assertFalse([w for w in api.writes if w[0] == "PUT"])

    def test_default_mode_mergeable_unknown_then_clean_notifies(self):
        api = FakeApi([dict(make_pr(5), mergeable=None)])
        seq = iter([None, True])
        orig = api.get
        api.get = lambda path: dict(orig(path), mergeable=next(seq)) if path.endswith("/pulls/5") else orig(path)
        self.assertEqual(go(api, dict(CFG, update_branch=False))[5]["decision"], "notify-owner")

    def test_stacked_child_conflicts_after_parent_squash_goes_to_draft(self):
        """#93 sat in Dad's queue conflicting: it was stacked on #91 and 91's squash merge rewrote the history."""
        err = mb.ApiError(422, "merge conflict between base and head")
        api = FakeApi([make_pr(93, ref="claude/feat-93-child")], update_errors={93: err})
        r = go(api)[93]
        self.assertEqual(r["decision"], "conflict")
        self.assertEqual(api.drafted, [93])
        self.assertTrue(api.prs[93]["draft"])
        self.assertIn("converted to draft", next(w for w in api.writes if w[1].endswith("/comments"))[2]["body"])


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
        api.old_runs["sha5"] = [{"path": ".github/workflows/repo-checks.yml"}]
        self.assertEqual(go(api, NOTIFY)[5]["decision"], "up-to-date")
        self.assertEqual([w[0] for w in api.writes], ["DELETE"])

    def test_up_to_date_with_all_runs_present_sends_nothing(self):
        api = FakeApi([make_pr(5)], behind={5: 0})
        api.old_runs["sha5"] = [{"path": ".github/workflows/repo-checks.yml"}]
        self.assertEqual(go(api, NOTIFY)[5]["decision"], "up-to-date")
        self.assertEqual(api.writes, [])

    def test_up_to_date_but_checks_never_started_is_dispatched_without_update_branch(self):
        # the owner brought the PR up to date (a push by a token starts no workflows): dispatch is not a push to the PR
        api = FakeApi([make_pr(5)], behind={5: 0})
        r = go(api, dict(NOTIFY, dispatch_workflows=[], dispatch_pr_workflows=["repo-checks.yml", "gate.yml"]))[5]
        self.assertEqual(r["decision"], "redispatched")
        self.assertFalse([w for w in api.writes if w[0] == "PUT"])
        posts = [w for w in api.writes if "/dispatches" in w[1]]
        self.assertEqual(len(posts), 2)
        self.assertEqual(posts[0][2], {"ref": "claude/feat-5-x", "inputs": {"pr": "5"}})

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


class CallerWiring(unittest.TestCase):
    """#144: pull_request_target runs end in startup_failure in this repo; the guard listens on pull_request."""

    def read(self, *parts):
        import os
        with open(os.path.join(os.path.dirname(__file__), "..", "..", *parts), encoding="utf-8") as f:
            return f.read()

    def test_callers_use_pull_request_not_target_and_a_base_toolkit(self):
        for path in ((".github", "workflows", "refresh-prs.yml"), ("examples", "refresh-open-prs", "refresh-open-prs-caller.yml")):
            text = self.read(*path)
            self.assertNotIn("pull_request_target:", text, path)
            self.assertIn("  pull_request:", text, path)
        self.assertIn("github.event.pull_request.base.sha || github.sha", self.read(".github", "workflows", "refresh-prs.yml"))

    def test_reusable_workflow_maps_pull_request_to_guard(self):
        wf = self.read(".github", "workflows", "refresh-open-prs.yml")
        self.assertIn("github.event_name == 'pull_request')", wf)
        self.assertNotIn("pull_request_target", wf.replace("# ", ""))  # no stale mention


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
        self.assertEqual(r.call_args[0][1:], ("batch/x", {"dispatch_workflows": ["a.yml", "b.yml"], "dispatch_pr_workflows": [], "max_prs": 5, "update_branch": False, "qa_gates": [], "ignore_workflows": [], "protected_paths": []}))

    def test_bad_max_and_missing_env_exit_2(self):
        base = {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": REPO, "GITHUB_REF_NAME": "main"}
        self.assertEqual(self.run_main(["--max-prs", "0"], base)[0], 2)
        self.assertEqual(self.run_main([], {})[0], 2)

    def test_error_result_exits_1(self):
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": REPO, "GITHUB_REF_NAME": "main"},
                             clear=True), redirect_stdout(io.StringIO()), \
                mock.patch.object(rf, "run", return_value=[{"pr": 1, "decision": "error", "reasons": ["x"]}]):
            self.assertEqual(rf.main([]), 1)


class DispatchPrWorkflows(unittest.TestCase):
    def test_pr_workflows_get_the_pr_number_as_input_the_others_do_not(self):
        api = FakeApi([make_pr(5)])
        cfg = dict(CFG, dispatch_workflows=["plain.yml"], dispatch_pr_workflows=["repo-checks.yml", "gate.yml"])
        self.assertEqual(go(api, cfg)[5]["decision"], "updated")
        posts = {w[1].split("/workflows/")[1].split("/")[0]: w[2] for w in api.writes if "/dispatches" in w[1]}
        self.assertEqual(posts["plain.yml"], {"ref": "claude/feat-5-x"})
        for wf in ("repo-checks.yml", "gate.yml"):
            self.assertEqual(posts[wf], {"ref": "claude/feat-5-x", "inputs": {"pr": "5"}})

    def test_each_pr_gets_its_own_number(self):
        api = FakeApi([make_pr(5), make_pr(6)])
        go(api, dict(CFG, dispatch_workflows=[], dispatch_pr_workflows=["gate.yml"]))
        self.assertEqual(sorted(w[2]["inputs"]["pr"] for w in api.writes if "/dispatches" in w[1]), ["5", "6"])

    def test_missing_pr_workflow_runs_are_redispatched_with_the_input(self):
        api = FakeApi([make_pr(5)], behind={5: 0})
        r = go(api, dict(CFG, dispatch_workflows=[], dispatch_pr_workflows=["repo-checks.yml"]))[5]
        self.assertEqual(r["decision"], "redispatched")
        self.assertEqual(api.writes[-1][2], {"ref": "claude/feat-5-x", "inputs": {"pr": "5"}})

    def test_flag_and_env(self):
        env = {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": REPO, "INPUT_BRANCH": "main",
               "INPUT_DISPATCH_PR_WORKFLOWS": "a.yml\nb.yml"}
        with mock.patch.dict("os.environ", env, clear=True), redirect_stdout(io.StringIO()), \
                mock.patch.object(rf, "run", return_value=[]) as r:
            rf.main([])
        self.assertEqual(r.call_args[0][2]["dispatch_pr_workflows"], ["a.yml", "b.yml"])
        with mock.patch.dict("os.environ", {k: v for k, v in env.items() if k != "INPUT_DISPATCH_PR_WORKFLOWS"}, clear=True), \
                redirect_stdout(io.StringIO()), mock.patch.object(rf, "run", return_value=[]) as r:
            rf.main(["--dispatch-pr-workflows", "c.yml"])
        self.assertEqual(r.call_args[0][2]["dispatch_pr_workflows"], ["c.yml"])


ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
WORKFLOWS = os.path.join(ROOT, ".github", "workflows")


def read_wf(name):
    with open(os.path.join(WORKFLOWS, name), encoding="utf-8") as f:
        return f.read()


def block_list(text, key):
    """Lines of a `key: |` block scalar or a one-line `key: a.yml, b.yml` value (no YAML library needed)."""
    m = re.search(rf"^( *){key}:[ \t]*(\|[-+]?)?[ \t]*(.*)$", text, re.M)
    if not m:
        return []
    if not m.group(2):
        return [x.strip() for x in m.group(3).replace("\n", ",").split(",") if x.strip()]
    out = []
    for line in text[m.end():].splitlines()[1:]:
        if line.strip() and len(line) - len(line.lstrip()) <= len(m.group(1)):
            break
        if line.strip() and not line.strip().startswith("#"):
            out.append(line.strip())
    return out


def reported_checks(text):
    """Check names a workflow file reports: each job's `name:` (or its id), and `<id> / ` for a reusable-workflow job."""
    names, jobs = set(), text.split("\njobs:\n", 1)[1]
    for m in re.finditer(r"^  ([A-Za-z0-9_-]+):\n((?:    .*\n|\n)*)", jobs + "\n", re.M):
        job_id, body = m.groups()
        n = re.search(r"^    name: (.+)$", body, re.M)
        if re.search(r"^    uses: ", body, re.M):
            inner = re.search(r"uses: \./\.github/workflows/([\w.-]+)", body)
            sub = reported_checks(read_wf(inner.group(1))) if inner else set()
            names |= {f"{n.group(1).strip() if n else job_id} / {x}" for x in sub}
        else:
            names.add(n.group(1).strip() if n else job_id)
    return names


class DispatchListCoversRequiredChecks(unittest.TestCase):
    def test_every_required_check_of_the_merge_bot_is_dispatched_with_pr(self):
        required = block_list(read_wf("botvaerk-merge-bot.yml"), "required_checks")
        self.assertTrue(required, "could not read required_checks of botvaerk-merge-bot.yml")
        wfs = block_list(read_wf("refresh-prs.yml"), "dispatch_pr_workflows") + block_list(read_wf("refresh-prs.yml"), "dispatch_workflows")
        self.assertTrue(wfs)
        reported = set()
        for wf in wfs:
            text = read_wf(wf)
            self.assertIn("workflow_dispatch:", text, f"{wf} cannot be dispatched")
            self.assertRegex(text, r"workflow_dispatch:\n\s+inputs:\n\s+pr:", f"{wf} takes no input pr")
            reported |= reported_checks(text)
        self.assertEqual([r for r in required if r not in reported], [], f"dispatched workflows report only {sorted(reported)}")

    def test_the_reusable_workflow_has_the_input_and_passes_it_on(self):
        text = read_wf("refresh-open-prs.yml")
        self.assertIn("dispatch_pr_workflows:", text)
        self.assertIn("INPUT_DISPATCH_PR_WORKFLOWS: ${{ inputs.dispatch_pr_workflows }}", text)


if __name__ == "__main__":
    unittest.main()
