"""Tests for botvaerk_refresh_prs with a fake GitHub. Run: python3 -m unittest discover -s toolkit/tests -t toolkit"""
import io
import json
import os
import re
import unittest
from contextlib import redirect_stdout
from datetime import timedelta
from unittest import mock

from botvaerk_forge import ForgeError
from botvaerk_forge.fake import FakeForge
import botvaerk_refresh_prs as rf

REPO = "o/r"


def make_pr(n, base="main", sha=None, ref=None, draft=False, repo=REPO, labels=()):
    return {"number": n, "node_id": f"PR_{n}", "draft": draft, "labels": [{"name": x} for x in labels],
            "base": {"ref": base}, "head": {"sha": sha or f"sha{n}", "ref": ref or f"claude/feat-{n}-x",
                                            "repo": {"full_name": repo}}}


class FakeApi(FakeForge):
    """The forge in a dict. update-branch moves the head sha (after `lag` polls); dispatch records the run and judges it."""

    def __init__(self, prs, behind=None, update_errors=None, lag=0, dry_run=False, judge=None):
        super().__init__(prs={p["number"]: p for p in prs}, repo=REPO, dry_run=dry_run,
                         files={p["number"]: [{"filename": "a.py", "additions": 50, "deletions": 0}] for p in prs})
        self.behind = behind if behind is not None else {p["number"]: 1 for p in prs}
        self.update_errors = update_errors or {}
        self.lag, self.polls, self.pending = lag, {}, {}
        self.runs_made, self.judge, self.old_runs = [], judge, {}
        self.drafted, self.graphql_error = [], False

    def check_runs(self, sha):
        return [{"path": f".github/workflows/{r['workflow']}"} for r in self.runs_made if r["sha"] == sha] \
            + self.old_runs.get(sha, [])

    def compare(self, base, head):
        return {"behind_by": self.behind[int(head[3:])]}

    def branch_sha(self, branch):
        return "b" * 40

    def get_pr(self, number):
        p = self.prs[number]
        if "mergeable" in p and not self.pending:
            return p
        if self.pending.get(number) is not None:
            self.polls[number] = self.polls.get(number, 0) + 1
            if self.polls[number] > self.lag:
                p["head"]["sha"] = self.pending.pop(number)
        return p

    def update_pr_branch(self, number, expected_sha):
        super().update_pr_branch(number, expected_sha)
        if number in self.update_errors:
            raise self.update_errors[number]
        assert expected_sha == self.prs[number]["head"]["sha"]
        self.pending[number] = f"merged{number}"

    def dispatch_workflow(self, workflow, ref, inputs=None):
        super().dispatch_workflow(workflow, ref, inputs)
        n = next(k for k, p in self.prs.items() if p["head"]["ref"] == ref)
        self.runs_made.append({"workflow": workflow, "ref": ref, "sha": self.prs[n]["head"]["sha"],
                               "conclusion": self.judge(self.prs[n]) if self.judge else "success"})

    def convert_to_draft(self, pr):
        if self.graphql_error:
            raise ForgeError(200, "Resource not accessible by integration", "convertPullRequestToDraft")
        super().convert_to_draft(pr)
        self.drafted.append(pr["number"])

    def remove_label(self, number, label):
        super().remove_label(number, label)
        self.prs[number]["labels"] = []


CFG = {"dispatch_workflows": ["pr-checks.yml"], "max_prs": 20, "sleep": lambda s: None, "update_branch": True}  # bot-merge mode


def go(api, cfg=None, branch="main"):
    return {r["pr"]: r for r in rf.run(api, branch, cfg or CFG)}


class Refresh(unittest.TestCase):
    def test_clean_update_then_dispatch_on_new_head(self):
        api = FakeApi([make_pr(5)])
        r = go(api)[5]
        self.assertEqual(r["decision"], "updated")
        self.assertEqual(api.runs_made, [{"workflow": "pr-checks.yml", "ref": "claude/feat-5-x", "sha": "merged5",
                                     "conclusion": "success"}])
        self.assertEqual([w[0] for w in api.writes], ["update_pr_branch", "dispatch_workflow"])

    def test_waits_for_the_merge_commit(self):
        api = FakeApi([make_pr(5)], lag=3)
        self.assertEqual(go(api)[5]["decision"], "updated")
        self.assertEqual(api.runs_made[0]["sha"], "merged5")

    def test_head_never_moves_is_an_error(self):
        api = FakeApi([make_pr(5)], lag=99)
        self.assertEqual(go(api, dict(CFG))[5]["decision"], "error")
        self.assertEqual(api.runs_made, [])

    def test_not_behind_but_checks_never_started_redispatches(self):
        api = FakeApi([make_pr(5)], behind={5: 0})
        self.assertEqual(go(api)[5]["decision"], "redispatched")
        self.assertEqual([w[0] for w in api.writes], ["dispatch_workflow"])
        self.assertEqual(api.runs_made[0]["ref"], "claude/feat-5-x")

    def test_not_behind_sends_nothing(self):
        api = FakeApi([make_pr(5)], behind={5: 0})
        api.old_runs["sha5"] = [{"path": ".github/workflows/pr-checks.yml"}]
        self.assertEqual(go(api)[5]["decision"], "up-to-date")
        self.assertEqual(api.writes, [])

    def test_comment_before_label(self):
        err = ForgeError(422, "merge conflict")
        api = FakeApi([make_pr(5)], update_errors={5: err})
        go(api)
        kinds = [w[0] for w in api.writes if w[0] != "update_pr_branch"]  # draft first, then the reason
        self.assertEqual(kinds, ["add_labels", "convert_to_draft", "add_comment"])

    def test_skipped_prs_do_not_use_cap_slots(self):
        api = FakeApi([make_pr(1, draft=True), make_pr(2, repo="x/f"), make_pr(3), make_pr(4)])
        out = go(api, dict(CFG, max_prs=1))
        self.assertEqual([out[n]["decision"] for n in (1, 2, 3, 4)], ["skip", "skip", "updated", "skip"])
        self.assertIn("max_prs", out[4]["reasons"][0])

    def test_conflict_labels_and_comments_once(self):
        err = ForgeError(422, "merge conflict between base and head")
        api = FakeApi([make_pr(5)], update_errors={5: err})
        self.assertEqual(go(api)[5]["decision"], "conflict")
        self.assertIn(("add_labels", 5, ["needs:base-merge"]), api.writes)
        comment = next(w for w in api.writes if w[0] == "add_comment")[2]
        self.assertIn("bbbbbbbbbbbb", comment)
        self.assertIn("needs:base-merge", comment)
        self.assertEqual(api.drafted, [5])  # Ready means ready: a conflicting PR goes to draft
        self.assertEqual(api.runs_made, [])
        # next push: it is a draft now, so nothing more is sent
        self.assertEqual(go(api)[5]["decision"], "skip")
        self.assertEqual(len([w for w in api.writes if w[0] == "add_comment"]), 1)

    def test_workflow_file_change_is_handled_like_a_conflict(self):
        err = ForgeError(403, "refusing to allow a GitHub App to create or update workflow without workflows permission")
        api = FakeApi([make_pr(5)], update_errors={5: err})
        self.assertEqual(go(api)[5]["decision"], "conflict")

    def test_other_api_error_is_an_error_and_isolated(self):
        api = FakeApi([make_pr(5), make_pr(6)], update_errors={5: ForgeError(500, "boom")})
        out = go(api)
        self.assertEqual((out[5]["decision"], out[6]["decision"]), ("error", "updated"))

    def test_expected_head_sha_race_is_skipped_not_labelled(self):
        api = FakeApi([make_pr(5)], update_errors={5: ForgeError(422, "expected head sha didn't match current head ref")})
        self.assertEqual(go(api)[5]["decision"], "raced")
        self.assertEqual([w[0] for w in api.writes], ["update_pr_branch"])

    def test_clean_update_clears_old_conflict_label(self):
        api = FakeApi([make_pr(5, labels=["needs:base-merge"])])
        self.assertEqual(go(api)[5]["decision"], "updated")
        self.assertIn("remove_label", [w[0] for w in api.writes])

    def test_skips_draft_fork_and_main_head(self):
        api = FakeApi([make_pr(1, draft=True), make_pr(2, repo="x/fork"), make_pr(3, ref="main"), make_pr(4)])
        out = go(api)
        self.assertEqual([out[n]["decision"] for n in (1, 2, 3, 4)], ["skip", "skip", "skip", "updated"])
        self.assertEqual(len(api.runs_made), 1)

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

        def refuse(workflow, ref, inputs=None):
            raise ForgeError(422, "Workflow does not have 'workflow_dispatch' trigger")
        api.dispatch_workflow = refuse
        out = go(api)[5]
        self.assertEqual(out["decision"], "error")
        self.assertIn("pr-checks.yml", out["reasons"][0])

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
        self.assertEqual(len(api.runs_made), 1)
        self.assertEqual((api.runs_made[0]["ref"], api.runs_made[0]["sha"]), ("claude/feat-110-check-owner", "merged114"))
        self.assertEqual(api.runs_made[0]["conclusion"], "failure")


def wrun(i, conclusion="success", status="completed", name="repo checks", wf=1, pr=5, ref="claude/feat-5-x", event="pull_request"):
    return {"id": i, "workflow_id": wf, "run_number": i, "created_at": f"2026-01-01T00:00:{i:02d}Z", "status": status,
            "conclusion": conclusion, "name": name, "event": event, "pull_requests": [{"number": pr}], "head_branch": ref,
            "head_sha": "sha5", "head_repository": {"full_name": REPO}, "actor": {"login": "github-actions[bot]"},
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
        self.assertIn("converted to draft", [w for w in api.writes if w[0] == "add_comment"][0][2])

    def test_workflow_that_never_started_is_red(self):  # the PR 133 miss: a run with no jobs and conclusion failure
        self.assertEqual(self.judge(self.api([wrun(1, "startup_failure")]))["decision"], "drafted")

    def startup_then(self, *later):
        first = dict(wrun(1, "startup_failure"), head_sha="sha5")
        return self.judge(self.api([first, *later]))["decision"]

    def dispatched(self, i=2, conclusion="success", **kw):
        return dict(wrun(i, conclusion, event="workflow_dispatch"), **{"head_sha": "sha5", "pull_requests": [], **kw})

    def test_newer_green_dispatch_clears_a_startup_failure(self):  # #389, whoever started the dispatch
        for login in ("github-actions[bot]", "someone"):
            run = self.dispatched(actor={"login": login}, triggering_actor={"login": login})
            self.assertEqual(self.startup_then(run), "ok", login)

    def test_newer_green_pull_request_run_clears_a_startup_failure(self):
        self.assertEqual(self.startup_then(dict(wrun(2), head_sha="sha5")), "ok")

    def test_startup_failure_stays_red_without_a_matching_newer_green_run(self):
        cases = {"older": self.dispatched(0), "other workflow": self.dispatched(workflow_id=2),
                 "other sha": self.dispatched(head_sha="old"), "other branch": self.dispatched(head_branch="x"),
                 "other repo": self.dispatched(head_repository={"full_name": "someone/else"}),
                 "other event": self.dispatched(event="push"), "running": self.dispatched(status="in_progress"),
                 "skipped": self.dispatched(conclusion="skipped"), "failed": self.dispatched(conclusion="failure")}
        for name, run in cases.items():
            self.assertEqual(self.startup_then(run), "drafted", name)

    def test_the_newest_finished_dispatch_decides(self):
        green, red = self.dispatched(2), self.dispatched(3, "failure")
        self.assertEqual(self.startup_then(green, red), "drafted")
        self.assertEqual(self.startup_then(self.dispatched(2, "failure"), self.dispatched(3)), "ok")

    def test_a_green_dispatch_does_not_clear_a_failed_run(self):
        first = dict(wrun(1, "failure"), head_sha="sha5")
        self.assertEqual(self.judge(self.api([first, self.dispatched()]))["decision"], "drafted")

    def test_green_and_cancelled_stay_ready(self):
        api = self.api([wrun(1, "success"), wrun(2, "cancelled", wf=2, name="x")])
        self.assertEqual(self.judge(api)["decision"], "ok")
        self.assertEqual(api.drafted, [])

    def test_the_twin_of_a_cancelled_run_decides(self):  # #447
        twin = {"created_at": "2026-01-01T00:00:05Z", "head_sha": "sha5"}
        for conclusion, decision in (("success", "ok"), ("failure", "drafted")):
            api = self.api([dict(wrun(1, conclusion), **twin), dict(wrun(2, "cancelled"), **twin)])
            self.assertEqual(self.judge(api)["decision"], decision, conclusion)

    def test_latest_run_wins_so_a_green_rerun_clears_red(self):
        self.assertEqual(self.judge(self.api([wrun(1, "failure"), wrun(2, "success")]))["decision"], "ok")

    def test_conflict_drafts(self):
        api = self.api([wrun(1)], pr=dict(make_pr(5), mergeable=False))
        self.assertEqual(self.judge(api)["decision"], "drafted")
        self.assertIn("conflicts", api.writes[-1][2])

    def test_qa_pass_stays_ready_missing_or_fail_drafts(self):
        self.assertEqual(self.judge(self.api([wrun(1)], comments=[QA_PASS]), qa=["validate\u2192deliver"])["decision"], "ok")
        self.assertEqual(self.judge(self.api([wrun(1)]), qa=["validate\u2192deliver"])["decision"], "drafted")
        self.assertEqual(self.judge(self.api([wrun(1)], comments=[QA_PASS, QA_FAIL]), qa=["validate\u2192deliver"])["decision"], "drafted")

    def test_trivial_self_check_is_measured_by_the_guard(self):
        mark = {"body": "QA: self-check (trivial)"}
        gates = ["validate\u2192deliver"]
        api = self.api([wrun(1)], comments=[mark])
        api.files[5] = [{"filename": "README.md", "additions": 2, "deletions": 1}]
        self.assertEqual(self.judge(api, qa=gates)["decision"], "ok")
        api = self.api([wrun(1)], comments=[mark])  # default fixture diff is 50 lines: not trivial
        self.assertEqual(self.judge(api, qa=gates)["decision"], "drafted")
        api = self.api([wrun(1)], comments=[mark])
        api.files[5] = [{"filename": "toolkit/x.py", "additions": 1, "deletions": 0}]
        self.assertEqual(self.judge(api, qa=gates)["decision"], "drafted")

    def test_trivial_guard_rename_and_binary_are_not_trivial(self):
        mark = {"body": "QA: self-check (trivial)"}
        gates = ["validate\u2192deliver"]
        api = self.api([wrun(1)], comments=[mark])
        api.files[5] = [{"filename": "docs/ci.yml", "previous_filename": ".github/workflows/ci.yml", "additions": 0, "deletions": 0}]
        self.assertEqual(self.judge(api, qa=gates)["decision"], "drafted")
        api = self.api([wrun(1)], comments=[mark])
        api.files[5] = [{"filename": "logo.png", "additions": 0, "deletions": 0}]
        self.assertEqual(self.judge(api, qa=gates)["decision"], "drafted")

    def test_guard_protected_paths_come_from_the_project(self):
        mark = {"body": "QA: self-check (trivial)"}
        api = self.api([wrun(1)], comments=[mark])
        api.files[5] = [{"filename": "scripts/x.py", "additions": 1, "deletions": 0}]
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
        self.assertFalse([w for w in api.writes if w[0] == "add_comment"])

    def judge_raw(self, api):
        return rf.guard(api, EVENT, {"qa_gates": [], "sleep": lambda s: None})[0]

    def test_mergeable_unknown_polls_then_decides(self):
        api = self.api([wrun(1)], pr=dict(make_pr(5), mergeable=None))
        seq = iter([None, None, False])
        orig = api.get_pr
        api.get_pr = lambda n: dict(orig(n), mergeable=next(seq))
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
        self.assertIn("remove_label", [w[0] for w in api.writes])

    def test_dry_run_drafts_nothing(self):
        api = self.api([wrun(1, "failure")])
        api.dry_run = True
        self.assertEqual(self.judge(api)["decision"], "drafted")
        self.assertEqual(api.writes, [])


class GuardStaleRedRun(unittest.TestCase):
    """#192: "ready for review" and labels start a new gate run that may not be listed when the guard reads."""

    def judge(self, later=(), event="ready_for_review", age=5):
        api = FakeApi([dict(make_pr(5), mergeable=True)])
        api.old_runs["sha5"] = [wrun(1, "failure", name="Merge: Gate", wf=9)]
        api.events[5] = [{"event": event, "created_at": "2026-01-01T00:00:10Z"}]
        self.slept = []

        def sleep(seconds):
            self.slept.append(seconds)
            api.old_runs["sha5"] = api.old_runs["sha5"] + list(later)
        now = rf.mb.parse_time("2026-01-01T00:00:10Z") + timedelta(seconds=age)
        return rf.guard(api, EVENT, {"qa_gates": [], "sleep": sleep, "now": lambda: now})[0]["decision"]

    def gate(self, **kw):
        return wrun(11, name="Merge: Gate", wf=9, **kw)

    def test_a_newer_green_or_running_run_keeps_the_pr_ready(self):
        for later in (self.gate(), self.gate(conclusion=None, status="in_progress")):
            for event in ("ready_for_review", "labeled"):
                self.assertEqual(self.judge([later], event), "ok", (later["status"], event))
                self.assertEqual(self.slept, [55])

    def test_a_newer_red_run_or_none_drafts(self):
        self.assertEqual(self.judge([self.gate(conclusion="failure")]), "drafted")
        self.assertEqual(self.judge(), "drafted")
        self.assertEqual(self.slept, [55])

    def test_an_old_or_unrelated_event_drafts_at_once(self):
        for kw in ({"age": 60}, {"event": "assigned"}):
            self.assertEqual(self.judge([self.gate()], **kw), "drafted", kw)
            self.assertEqual(self.slept, [])

    def test_the_gate_runs_on_ready_for_review_and_wakes_the_guard(self):
        gate, refresh = read_wf("merge-gate.yml"), read_wf("merge-refresh-prs.yml")
        self.assertIn("types: [opened, reopened, synchronize, labeled, ready_for_review]", gate)
        name = re.search(r'^name: "(.+)"$', gate, re.M).group(1)
        self.assertIn(f'"{name}"', re.search(r"workflow_run:.*\n\s*workflows: \[(.+)\]", refresh).group(1))


class Regression93(unittest.TestCase):
    def test_default_mode_drafts_a_conflicting_behind_pr_without_pushing(self):
        """In the default (no bot push) mode the conflict is read from GitHub's mergeable flag."""
        api = FakeApi([dict(make_pr(93, ref="claude/feat-93-child"), mergeable=False)])
        r = go(api, dict(CFG, update_branch=False))[93]
        self.assertEqual(r["decision"], "conflict")
        self.assertEqual(api.drafted, [93])
        self.assertFalse([w for w in api.writes if w[0] == "update_pr_branch"])

    def test_default_mode_mergeable_unknown_then_clean_notifies(self):
        api = FakeApi([dict(make_pr(5), mergeable=None)])
        seq = iter([None, True])
        orig = api.get_pr
        api.get_pr = lambda n: dict(orig(n), mergeable=next(seq))
        self.assertEqual(go(api, dict(CFG, update_branch=False))[5]["decision"], "notify-owner")

    def test_stacked_child_conflicts_after_parent_squash_goes_to_draft(self):
        """#93 sat in the owner's queue conflicting: it was stacked on #91 and 91's squash merge rewrote the history."""
        err = ForgeError(422, "merge conflict between base and head")
        api = FakeApi([make_pr(93, ref="claude/feat-93-child")], update_errors={93: err})
        r = go(api)[93]
        self.assertEqual(r["decision"], "conflict")
        self.assertEqual(api.drafted, [93])
        self.assertTrue(api.prs[93]["draft"])
        self.assertIn("converted to draft", next(w for w in api.writes if w[0] == "add_comment")[2])


NOTIFY = dict(CFG, update_branch=False)


class NotifyOwner(unittest.TestCase):
    """Rule (#137): the bot never pushes to a PR branch by default; a bot commit makes pull_request checks wait for approval."""

    def test_default_never_calls_update_branch_or_dispatch(self):
        api = FakeApi([make_pr(5)])
        r = go(api, NOTIFY)[5]
        self.assertEqual(r["decision"], "notify-owner")
        self.assertFalse([w for w in api.writes if w[0] in ("update_pr_branch", "dispatch_workflow")])
        self.assertEqual(api.runs_made, [])

    def test_comment_and_label_once_per_base_tip(self):
        api = FakeApi([make_pr(5)])
        go(api, NOTIFY)
        self.assertEqual([w[0] for w in api.writes], ["add_labels", "add_comment"])
        body = api.writes[1][2]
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
        self.assertEqual([w[0] for w in api.writes], ["add_labels"])

    def test_up_to_date_with_label_clears_it(self):
        api = FakeApi([make_pr(5, labels=["needs:base-merge"])], behind={5: 0})
        api.old_runs["sha5"] = [{"path": ".github/workflows/pr-checks.yml"}]
        self.assertEqual(go(api, NOTIFY)[5]["decision"], "up-to-date")
        self.assertEqual([w[0] for w in api.writes], ["remove_label"])

    def test_up_to_date_with_all_runs_present_sends_nothing(self):
        api = FakeApi([make_pr(5)], behind={5: 0})
        api.old_runs["sha5"] = [{"path": ".github/workflows/pr-checks.yml"}]
        self.assertEqual(go(api, NOTIFY)[5]["decision"], "up-to-date")
        self.assertEqual(api.writes, [])

    def test_up_to_date_but_checks_never_started_is_dispatched_without_update_branch(self):
        # the owner brought the PR up to date (a push by a token starts no workflows): dispatch is not a push to the PR
        api = FakeApi([make_pr(5)], behind={5: 0})
        r = go(api, dict(NOTIFY, dispatch_workflows=[], dispatch_pr_workflows=["pr-checks.yml", "gate.yml"]))[5]
        self.assertEqual(r["decision"], "redispatched")
        self.assertFalse([w for w in api.writes if w[0] == "update_pr_branch"])
        posts = [w for w in api.writes if w[0] == "dispatch_workflow"]
        self.assertEqual(len(posts), 2)
        self.assertEqual(posts[0], ("dispatch_workflow", "pr-checks.yml", "claude/feat-5-x", {"pr": "5"}))

    def test_workflow_and_script_default_to_no_bot_push(self):
        import os
        wf = open(os.path.join(os.path.dirname(__file__), "..", "..", ".github", "workflows", "reusable-refresh-open-prs.yml"),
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
        for path in ((".github", "workflows", "merge-refresh-prs.yml"), ("examples", "refresh-open-prs", "refresh-open-prs-caller.yml")):
            text = self.read(*path)
            self.assertNotIn("pull_request_target:", text, path)
            self.assertIn("  pull_request:", text, path)
        self.assertIn("github.event.pull_request.base.sha || github.sha", self.read(".github", "workflows", "merge-refresh-prs.yml"))

    def test_reusable_workflow_maps_pull_request_to_guard(self):
        wf = self.read(".github", "workflows", "reusable-refresh-open-prs.yml")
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
        cfg = dict(CFG, dispatch_workflows=["plain.yml"], dispatch_pr_workflows=["pr-checks.yml", "gate.yml"])
        self.assertEqual(go(api, cfg)[5]["decision"], "updated")
        posts = {w[1]: w[2:] for w in api.writes if w[0] == "dispatch_workflow"}
        self.assertEqual(posts["plain.yml"], ("claude/feat-5-x",))
        for wf in ("pr-checks.yml", "gate.yml"):
            self.assertEqual(posts[wf], ("claude/feat-5-x", {"pr": "5"}))

    def test_each_pr_gets_its_own_number(self):
        api = FakeApi([make_pr(5), make_pr(6)])
        go(api, dict(CFG, dispatch_workflows=[], dispatch_pr_workflows=["gate.yml"]))
        self.assertEqual(sorted(w[3]["pr"] for w in api.writes if w[0] == "dispatch_workflow"), ["5", "6"])

    def test_missing_pr_workflow_runs_are_redispatched_with_the_input(self):
        api = FakeApi([make_pr(5)], behind={5: 0})
        r = go(api, dict(CFG, dispatch_workflows=[], dispatch_pr_workflows=["pr-checks.yml"]))[5]
        self.assertEqual(r["decision"], "redispatched")
        self.assertEqual(api.writes[-1][3], {"pr": "5"})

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
    def test_every_pr_check_of_the_merge_bot_is_dispatched_with_pr(self):
        required = block_list(read_wf("merge-bot.yml"), "pr_checks")
        self.assertTrue(required, "could not read pr_checks of merge-bot.yml")
        wfs = block_list(read_wf("merge-refresh-prs.yml"), "dispatch_pr_workflows") + block_list(read_wf("merge-refresh-prs.yml"), "dispatch_workflows")
        self.assertTrue(wfs)
        reported = set()
        for wf in wfs:
            text = read_wf(wf)
            self.assertIn("workflow_dispatch:", text, f"{wf} cannot be dispatched")
            self.assertRegex(text, r"workflow_dispatch:\n\s+inputs:\n\s+pr:", f"{wf} takes no input pr")
            reported |= reported_checks(text)
        self.assertEqual([r for r in required if r not in reported], [], f"dispatched workflows report only {sorted(reported)}")

    def test_the_reusable_workflow_has_the_input_and_passes_it_on(self):
        text = read_wf("reusable-refresh-open-prs.yml")
        self.assertIn("dispatch_pr_workflows:", text)
        self.assertIn("INPUT_DISPATCH_PR_WORKFLOWS: ${{ inputs.dispatch_pr_workflows }}", text)


if __name__ == "__main__":
    unittest.main()
