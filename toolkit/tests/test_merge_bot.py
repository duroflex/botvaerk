"""Tests for botvaerk_merge_bot. Run: python3 -m unittest discover -s toolkit/tests -t toolkit"""
import inspect
import io
import json
import os
import re
import unittest
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

import botvaerk_merge_bot as bot

REPO = "o/r"
CFG = {"target_branches": ["batch/*"], "required_checks": ["build"], "post_merge_workflow": "post.yml",
       "sleep": lambda s: None}


def run_(i, name="build", conclusion="success", status="completed", wf=1, number=None, event="pull_request",
         prs=(7,), branch="feat", repo=REPO, actor=None, run_conclusion=None):
    """A workflow run with one job `name`, in scope for PR 7 by default; returns (run, job). run_conclusion sets the
    run-level conclusion (absent by default, as the job's `conclusion` is what most tests exercise)."""
    run = {"id": i, "workflow_id": wf, "run_number": number or i, "created_at": f"2026-01-01T00:00:{i:02d}Z",
           "status": status, "event": event, "pull_requests": [{"number": n} for n in prs], "head_branch": branch,
           "head_repository": {"full_name": repo}}
    if event == "workflow_dispatch":  # dispatch runs default to the Actions bot; pass actor= to override
        actor = actor or "github-actions[bot]"
    if actor:
        run["actor"] = run["triggering_actor"] = {"login": actor}
    if run_conclusion:
        run["conclusion"] = run_conclusion
    job = {"name": name, "status": status, "conclusion": conclusion if status == "completed" else None}
    return run, job


def make_pr(**kw):
    pr = {"number": 7, "state": "open", "draft": False, "mergeable": True, "labels": [{"name": "merge:ready"}],
          "base": {"ref": "batch/x", "repo": {"full_name": REPO}},
          "head": {"sha": "abc", "ref": "feat", "repo": {"full_name": REPO}}}
    pr.update(kw)
    return pr


class FakeApi:
    def __init__(self, runs=None, files=None, default="main", pr=None, dry_run=False):
        self.repo, self.dry_run = REPO, dry_run
        self.runs = [run_(1)] if runs is None else runs
        self.jobs = {r["id"]: [] for r, _ in self.runs}
        for r, j in self.runs:
            self.jobs[r["id"]].append(j)
        self.files = files or [{"filename": "src/a.py"}]
        self.default, self.pr = default, pr or make_pr()
        self.writes, self.gets, self.fresh = [], [], None
        self.compare = {"status": "behind", "ahead_by": 0, "behind_by": 3}

    def get(self, path):
        self.gets.append(path)
        if path == f"/repos/{REPO}":
            return {"default_branch": self.default}
        if path.startswith(f"/repos/{REPO}/compare/"):
            return self.compare
        if path.startswith(f"/repos/{REPO}/pulls/7"):
            self.pr_gets = getattr(self, "pr_gets", 0) + 1
            # first GET is the event's PR; later GETs (pre-merge re-fetch) may see a changed PR
            return self.fresh if self.fresh is not None and self.pr_gets > 1 else self.pr
        if path.startswith(f"/repos/{REPO}/issues/") and getattr(self, "issues", None) is not None:
            n = int(path.rsplit("/", 1)[1])
            if n not in self.issues:
                raise bot.ApiError(404, "Not Found")
            return self.issues[n]
        raise AssertionError(path)

    def paged(self, path, key=None):
        self.gets.append(path)
        if "/actions/runs?head_sha=" in path:
            return [r for r, _ in self.runs]
        if path.endswith("/jobs"):
            return self.jobs[int(path.split("/")[-2])]
        if path.endswith("/files"):
            return self.files
        if "pulls?state=open" in path:
            return [self.pr]
        if "/issues?state=open&labels=merge%3Aready" in path:
            return getattr(self, "labelled", [{"number": 7, "pull_request": {}}])
        raise AssertionError(path)

    def request(self, method, path, body=None):
        assert not self.dry_run, "write in dry-run"
        self.writes.append((method, path, body))
        return {}


def decide(api=None, cfg=None, pr=None):
    api = api or FakeApi()
    return bot.evaluate(api, pr or api.pr, cfg or CFG)


orig = bot.find_prs


class Refusals(unittest.TestCase):
    def test_happy_path(self):
        self.assertEqual(decide(), ("merge", []))

    def test_base_not_matching_targets(self):
        pr = make_pr(base={"ref": "feature/x", "repo": {"full_name": REPO}})
        d, r = decide(FakeApi(pr=pr))
        self.assertEqual(d, "skip")   # belongs to another bot: left alone, no comment, label kept
        self.assertIn("target_branches", r[0])

    def test_hard_block_main_release_default_even_with_star(self):
        cfg = dict(CFG, target_branches=["*"])
        for base in ("main", "release", "trunk"):
            pr = make_pr(base={"ref": base, "repo": {"full_name": REPO}})
            d, r = decide(FakeApi(pr=pr, default="trunk"), cfg)
            self.assertEqual(d, "refuse", base)
            self.assertIn("never merged", r[0])

    def test_allow_trunk_accepts_main_but_never_release_nor_by_default(self):
        cfg = dict(CFG, target_branches=["main", "release"], allow_trunk=True)
        d, _ = decide(FakeApi(pr=make_pr(base={"ref": "main", "repo": {"full_name": REPO}}), default="main"), cfg)
        self.assertEqual(d, "merge")
        d, r = decide(FakeApi(pr=make_pr(base={"ref": "release", "repo": {"full_name": REPO}}), default="main"), cfg)
        self.assertEqual(d, "refuse")
        self.assertIn("never merged", r[0])
        d, _ = decide(FakeApi(pr=make_pr(base={"ref": "main", "repo": {"full_name": REPO}}), default="main"),
                      dict(cfg, allow_trunk=False))
        self.assertEqual(d, "refuse")

    def test_missing_check(self):
        d, r = decide(FakeApi(runs=[]))
        self.assertEqual(d, "wait")
        self.assertIn("not present", r[0])
        d, r = decide(FakeApi(runs=[run_(1, name="other", status="in_progress")]))
        self.assertEqual(d, "wait")

    def test_name_never_reported_by_completed_runs_refuses(self):
        d, r = decide(FakeApi(runs=[run_(1, name="other")]))
        self.assertEqual(d, "refuse")
        self.assertIn("never reported", r[0])
        self.assertIn("typos", r[0])

    def test_failed_check(self):
        d, _ = decide(FakeApi(runs=[run_(1, conclusion="failure")]))
        self.assertEqual(d, "refuse")

    def test_empty_required_checks(self):
        d, _ = decide(cfg=dict(CFG, required_checks=[]))
        self.assertEqual(d, "refuse")

    def test_substring_name_does_not_count(self):
        d, _ = decide(FakeApi(runs=[run_(1, name="build (linux)")]))
        self.assertEqual(d, "refuse")

    def test_protected_paths(self):
        for f in (".github/workflows/a.yml", ".github/actions/x/action.yml", ".github/CODEOWNERS",
                  ".botvaerk/config.json", "toolkit/x.py"):
            d, r = decide(FakeApi(files=[{"filename": "ok.md"}, {"filename": f}]))
            self.assertEqual(d, "refuse", f)
            self.assertIn(f, r[0])

    def test_codeowners_root_and_docs_protected(self):
        for f in ("CODEOWNERS", "docs/CODEOWNERS"):
            self.assertEqual(decide(FakeApi(files=[{"filename": f}]))[0], "refuse", f)

    def test_extra_protected_paths_from_input(self):
        cfg = dict(CFG, protected_paths=["scripts/check_fragments.py", "/ops/"])
        for f in ("scripts/check_fragments.py", "ops/x.yml"):
            d, r = decide(FakeApi(files=[{"filename": f}]), cfg)
            self.assertEqual(d, "refuse", f)
            self.assertIn(f, r[0])
        self.assertEqual(decide(FakeApi(files=[{"filename": "scripts/other.py"}]), cfg)[0], "merge")
        self.assertEqual(decide(FakeApi(files=[{"filename": "scripts/check_fragments.py"}]))[0], "merge")

    def test_protected_paths_env_and_flag(self):
        import os, tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"pull_request": {"number": 7}}, f)
        self.addCleanup(os.unlink, f.name)
        seen = []
        env = {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": REPO, "INPUT_PROTECTED_PATHS": "a/b,\nc/"}
        with mock.patch.dict(os.environ, env), mock.patch.object(bot, "run", lambda api, e, cfg, d: seen.append(cfg) or []):
            bot.main(["--event-path", f.name])
            bot.main(["--event-path", f.name, "--protected-paths", "x/y"])
        self.assertEqual([c["protected_paths"] for c in seen], [["a/b", "c/"], ["x/y"]])

    def test_protected_path_by_rename(self):
        d, _ = decide(FakeApi(files=[{"filename": "x.yml", "previous_filename": ".github/workflows/a.yml"}]))
        self.assertEqual(d, "refuse")

    def test_mergeable_false_null_and_draft(self):
        self.assertEqual(decide(pr=make_pr(mergeable=False))[0], "refuse")
        self.assertEqual(decide(pr=make_pr(draft=True))[0], "refuse")


class LandProtected(unittest.TestCase):
    """Opt-in `land_protected`: a protected-path PR lands only with deep-tier QA PASS and the extra checks green."""
    PATH = [{"filename": ".github/workflows/a.yml"}]

    HEAD = "abc1234def5678"

    def qa(self, model="Claude Opus 4.7", verdict="PASS", assoc="OWNER", reviewed="abc1234", extra=""):
        rev = f"Reviewed head: {reviewed}\n" if reviewed else ""
        return {"id": 1, "created_at": "2026-01-01T00:00:00Z", "author_association": assoc,
                "body": f"### QA report\nQA by: qa thread | {model}\n{rev}Overall: {verdict}\n{extra}"}

    def go(self, labels=("merge:ready",), comments=None, extra=("env-only",), on=True,
           built="Built by: dev | Sonnet 5.5", runs=None, body=None):
        pr = make_pr(labels=[{"name": n} for n in labels], body=built if body is None else body,
                     head={"sha": self.HEAD, "ref": "feat", "repo": {"full_name": REPO}})
        api = FakeApi(runs=runs or [run_(1), run_(2, name="env-only", wf=2)], files=self.PATH, pr=pr)
        comments = [self.qa()] if comments is None else comments
        orig_paged = api.paged
        api.paged = lambda path, key=None: comments if path.endswith("/comments") else orig_paged(path, key)
        cfg = dict(CFG, land_protected=on, protected_required_checks=list(extra))
        return bot.evaluate(api, pr, cfg)

    def test_default_off_unchanged(self):
        d, r = self.go(on=False)
        self.assertEqual(d, "refuse")
        self.assertIn("decide how PRs are judged", r[0])
        api = FakeApi(files=self.PATH)   # key absent entirely
        self.assertEqual(bot.evaluate(api, api.pr, CFG)[0], "refuse")

    def test_on_all_conditions_lands(self):
        self.assertEqual(self.go(), ("merge", []))

    def test_labels_are_not_consulted(self):
        self.assertEqual(self.go(labels=("merge:ready",))[0], "merge")
        self.assertEqual(self.go(labels=("merge:ready", "qa:tier-deep", "qa:done"))[0], "merge")

    def test_stale_or_unstated_qa_head_refused(self):
        for rep, why in ((self.qa(reviewed="0000000"), "re-run QA"), (self.qa(reviewed=""), "Reviewed head"),
                         (self.qa(reviewed="abc12"), "7 or more hex")):
            d, r = self.go(comments=[rep])
            self.assertEqual(d, "refuse")
            self.assertIn(why, " ".join(r))
        self.assertEqual(self.go(comments=[self.qa(reviewed=self.HEAD)])[0], "merge")   # a full sha matches too

    def test_no_qa_report_or_not_pass_refused(self):
        self.assertIn("QA report", " ".join(self.go(comments=[])[1]))
        self.assertEqual(self.go(comments=[self.qa(verdict="FAIL")])[0], "refuse")
        self.assertEqual(self.go(comments=[self.qa(assoc="NONE")])[0], "refuse")   # stranger's report does not count

    def test_qa_model_rules(self):
        opus_b, sonnet_b = "Built by: dev | Opus 4.7", "Built by: dev | Sonnet 5.5"
        d, r = self.go(comments=[self.qa(model="Claude Sonnet 5.5")], built="Built by: dev | Haiku 4.5")
        self.assertEqual(d, "refuse")
        self.assertIn("Opus-family", " ".join(r))
        self.assertEqual(self.go(comments=[self.qa(model="Claude Opus 5.5")], built=opus_b)[0], "refuse")
        self.assertEqual(self.go(comments=[self.qa(model="Sonnet 5.5")], built=opus_b)[0], "merge")
        self.assertEqual(self.go(comments=[self.qa(model="Opus 5.5")], built=sonnet_b)[0], "merge")
        self.assertEqual(self.go(comments=[self.qa(model="Claude Haiku 4.5")])[0], "refuse")
        self.assertEqual(self.go(comments=[self.qa(model="Claude Haiku 4.5")], built=opus_b)[0], "refuse")
        self.assertEqual(self.go(comments=[self.qa(model="haiku (not opus)")])[0], "refuse")

    def test_builder_claimed_by_the_report_is_ignored(self):
        rep = self.qa(model="Opus 5.5", extra="Built by: x | Haiku\n")
        self.assertEqual(self.go(comments=[rep], built="")[0], "refuse")   # no Built by outside the report
        rep = self.qa(model="Sonnet 5.5", extra="Built by: x | Opus 4.7\n")
        d, r = self.go(comments=[rep], built="Built by: dev | Haiku 4.5")   # the PR body wins
        self.assertEqual(d, "refuse")

    def test_extra_check_missing_failed_or_pending(self):
        d, r = self.go(runs=[run_(1)])
        self.assertEqual(d, "refuse")
        self.assertIn("env-only", " ".join(r))
        d, r = self.go(runs=[run_(1), run_(2, name="env-only", wf=2, conclusion="failure")])
        self.assertEqual((d, "env-only" in " ".join(r)), ("refuse", True))
        self.assertEqual(self.go(runs=[run_(1), run_(2, name="env-only", wf=2, status="in_progress")])[0], "wait")

    def test_fork_still_skipped_and_non_protected_unaffected(self):
        pr = make_pr(labels=[{"name": "merge:ready"}], head={"sha": "abc", "ref": "f", "repo": {"full_name": "x/y"}})
        api = FakeApi(files=self.PATH, pr=pr)
        self.assertEqual(bot.evaluate(api, pr, dict(CFG, land_protected=True))[0], "skip")
        api = FakeApi(files=[{"filename": "src/a.py"}])
        self.assertEqual(bot.evaluate(api, api.pr, dict(CFG, land_protected=True))[0], "merge")

    def test_input_plumbing(self):
        from botvaerk_next import common
        cfg = common.load_cfg({"INPUT_BASE": "next", "INPUT_LAND_PROTECTED": "true", "INPUT_PROTECTED_REQUIRED_CHECKS": "a, b"})
        self.assertEqual((cfg["land_protected"], cfg["protected_required_checks"]), (True, ["a", "b"]))
        self.assertFalse(common.load_cfg({"INPUT_BASE": "next"})["land_protected"])
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"pull_request": {"number": 7}}, f)
        self.addCleanup(os.unlink, f.name)
        seen = []
        env = {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": REPO}
        with mock.patch.dict(os.environ, env), mock.patch.object(bot, "run", lambda api, e, cfg, d: seen.append(cfg) or []):
            bot.main(["--event-path", f.name, "--land-protected", "true", "--protected-required-checks", "x,y"])
            bot.main(["--event-path", f.name])
        self.assertEqual([(c["land_protected"], c["protected_required_checks"]) for c in seen], [(True, ["x", "y"]), (False, [])])


class Checks(unittest.TestCase):
    def test_superseded_failure_then_success(self):
        runs = [run_(1, conclusion="failure", wf=1), run_(2, wf=1)]
        self.assertEqual(decide(FakeApi(runs=runs))[0], "merge")

    def test_newer_failure_after_success(self):
        runs = [run_(1, wf=1), run_(2, conclusion="failure", wf=1)]
        self.assertEqual(decide(FakeApi(runs=runs))[0], "refuse")

    def test_same_workflow_rerun_same_sha_success_after_failure(self):
        runs = [run_(5, conclusion="failure", wf=1, number=3), run_(4, wf=1, number=3)]
        runs = [(dict(runs[0][0], run_number=3), runs[0][1]), (dict(runs[1][0], run_number=4), runs[1][1])]
        self.assertEqual(decide(FakeApi(runs=runs))[0], "merge")

    def test_failed_check(self):
        d, r = decide(FakeApi(runs=[run_(1, conclusion="failure")]))
        self.assertEqual(d, "refuse")
        self.assertIn("concluded `failure`", r[0])

    def test_cancelled_and_timed_out_refuse(self):
        for c in ("cancelled", "timed_out", "skipped"):
            self.assertEqual(decide(FakeApi(runs=[run_(1, conclusion=c)]))[0], "refuse", c)

    def test_queued_or_running_waits(self):
        for st in ("queued", "in_progress"):
            d, r = decide(FakeApi(runs=[run_(1, status=st)]))
            self.assertEqual(d, "wait", st)
            self.assertIn(st, r[0])

    def test_rerun_in_progress_after_success_waits(self):
        d, _ = decide(FakeApi(runs=[run_(1), run_(2, status="in_progress")]))
        self.assertEqual(d, "wait")

    def test_failure_beats_wait(self):
        cfg = dict(CFG, required_checks=["build", "lint"])
        runs = [run_(1, name="build", conclusion="failure", wf=1), run_(2, name="lint", status="queued", wf=2)]
        self.assertEqual(decide(FakeApi(runs=runs), cfg)[0], "refuse")

    def test_same_name_two_workflows_one_fails(self):
        runs = [run_(1, wf=1), run_(2, conclusion="failure", wf=2)]
        self.assertEqual(decide(FakeApi(runs=runs))[0], "refuse")
        runs = [run_(1, conclusion="failure", wf=1), run_(2, wf=2)]
        self.assertEqual(decide(FakeApi(runs=runs))[0], "refuse")

    def test_same_name_two_workflows_both_succeed(self):
        self.assertEqual(decide(FakeApi(runs=[run_(1, wf=1), run_(2, wf=2)]))[0], "merge")

    def test_mergeable_null_waits_after_three_refetches(self):
        sleeps = []
        api = FakeApi(pr=make_pr(mergeable=None))
        d, r = decide(api, dict(CFG, sleep=sleeps.append))
        self.assertEqual(d, "wait")
        self.assertEqual(len(sleeps), 3)
        self.assertIn("not yet known", r[0])

    def test_mergeable_null_resolves_on_refetch(self):
        api = FakeApi(pr=make_pr(mergeable=None))
        cfg = dict(CFG, sleep=lambda s: api.pr.update(mergeable=True))
        self.assertEqual(decide(api, cfg)[0], "merge")


class Scope(unittest.TestCase):
    def test_same_sha_two_prs_other_pr_run_ignored(self):
        # PR 8 (another branch) failed on the same SHA; it must not block PR 7, and its success must not help it.
        other = run_(2, conclusion="failure", wf=1, prs=(8,), branch="other")
        self.assertEqual(decide(FakeApi(runs=[run_(1, wf=1), other]))[0], "merge")
        d, r = decide(FakeApi(runs=[other]))
        self.assertEqual(d, "wait")

    def test_push_run_with_skipped_job_ignored(self):
        push = run_(2, conclusion="skipped", wf=1, event="push", prs=())
        self.assertEqual(decide(FakeApi(runs=[run_(1, wf=1), push]))[0], "merge")
        self.assertEqual(decide(FakeApi(runs=[push]))[0], "wait")

    def test_workflow_run_triggered_runs_ignored(self):
        wr = run_(2, conclusion="failure", wf=3, event="workflow_run")
        self.assertEqual(decide(FakeApi(runs=[run_(1, wf=1), wr]))[0], "merge")

    def test_fork_run_ignored(self):
        fork = run_(2, conclusion="failure", wf=1, repo="evil/r")
        self.assertEqual(decide(FakeApi(runs=[run_(1, wf=1), fork]))[0], "merge")
        fork_ok = run_(3, wf=1, repo="evil/r")
        self.assertEqual(decide(FakeApi(runs=[fork_ok]))[0], "wait")

    def test_match_by_head_branch_and_pull_request_target(self):
        r = run_(1, prs=(), branch="feat", event="pull_request_target")
        self.assertEqual(decide(FakeApi(runs=[r]))[0], "merge")

    def test_dispatch_run_counted_only_when_flag_on(self):
        d = run_(1, prs=(), branch="feat", event="workflow_dispatch")
        on = dict(CFG, accept_dispatch_runs=True)
        self.assertEqual(decide(FakeApi(runs=[d]), cfg=on)[0], "merge")
        self.assertEqual(decide(FakeApi(runs=[d]))[0], "wait")
        self.assertEqual(decide(FakeApi(runs=[d]), cfg=dict(CFG, accept_dispatch_runs=False))[0], "wait")

    def test_dispatch_failure_blocks_only_when_flag_on(self):
        ok = run_(1, wf=1)
        bad = run_(2, wf=2, conclusion="failure", prs=(), event="workflow_dispatch")
        self.assertEqual(decide(FakeApi(runs=[ok, bad]))[0], "merge")
        self.assertEqual(decide(FakeApi(runs=[ok, bad]), cfg=dict(CFG, accept_dispatch_runs=True))[0], "refuse")

    def test_dispatch_wrong_branch_fork_and_empty_ref_rejected(self):
        on = dict(CFG, accept_dispatch_runs=True)
        for kw in ({"branch": "other"}, {"repo": "evil/r"}, {"branch": ""}):
            d = run_(1, prs=(), event="workflow_dispatch", **kw)
            self.assertEqual(decide(FakeApi(runs=[d]), cfg=on)[0], "wait", kw)
        self.assertFalse(bot.in_scope(run_(1, prs=(), branch="", event="workflow_dispatch")[0], REPO, 7, "", True))

    def test_replacing_dispatch_judged_after_older_pr_run_and_cancelled_newest(self):
        on = dict(CFG, accept_dispatch_runs=True)
        D = dict(event="workflow_dispatch", prs=())

        def canc(i, **kw):
            r, j = run_(i, conclusion="cancelled", **kw)
            r["conclusion"] = "cancelled"
            return r, j
        for first, last, want in (("success", "success", "merge"), ("failure", "success", "merge"),
                                  ("success", "failure", "refuse")):
            runs = [run_(1, conclusion=first), canc(2), run_(3, conclusion=last, **D)]
            self.assertEqual(decide(FakeApi(runs=runs), cfg=on)[0], want, (first, last))
        # dispatch run that is itself unfinished: still a wait
        self.assertEqual(decide(FakeApi(runs=[run_(1), canc(2), run_(3, status="in_progress", **D)]), cfg=on)[0], "wait")

    def test_push_event_rejected_even_with_flag(self):
        push = run_(1, prs=(), event="push")
        self.assertEqual(decide(FakeApi(runs=[push]), cfg=dict(CFG, accept_dispatch_runs=True))[0], "wait")

    def test_flag_off_in_scope_unchanged(self):
        d = run_(1, prs=(7,), event="workflow_dispatch")[0]
        self.assertFalse(bot.in_scope(d, REPO, 7, "feat"))
        self.assertTrue(bot.in_scope(d, REPO, 7, "feat", True))

    def test_dispatch_by_human_ignored(self):
        on = dict(CFG, accept_dispatch_runs=True)
        d = run_(1, prs=(), event="workflow_dispatch", actor="mallory")
        self.assertEqual(decide(FakeApi(runs=[d]), cfg=on)[0], "wait")
        # human re-run of a bot dispatch: actor is the bot, triggering_actor is not
        rerun = run_(2, prs=(), event="workflow_dispatch")
        rerun[0]["triggering_actor"] = {"login": "mallory"}
        self.assertEqual(decide(FakeApi(runs=[rerun]), cfg=on)[0], "wait")
        # no actor info at all is not trusted
        anon = run_(3, prs=(), event="workflow_dispatch")
        anon[0].pop("actor"), anon[0].pop("triggering_actor")
        self.assertEqual(decide(FakeApi(runs=[anon]), cfg=on)[0], "wait")

    def test_rerun_of_bot_dispatch_by_human_counts(self):
        # voresborn #411: actor = the bot (original starter), triggering_actor = the human who clicked Re-run, attempt 2
        on = dict(CFG, accept_dispatch_runs=True)
        rerun = run_(1, prs=(), event="workflow_dispatch")
        rerun[0]["triggering_actor"] = {"login": "duroflex"}
        rerun[0]["run_attempt"] = 2
        self.assertTrue(bot.started_by_bot(rerun[0]))
        self.assertEqual(decide(FakeApi(runs=[rerun]), cfg=on)[0], "merge")

    def test_first_attempt_needs_bot_triggering_actor_and_actor(self):
        on = dict(CFG, accept_dispatch_runs=True)
        for attempt in (1, None, 0, "2", True):   # first attempt, missing, or malformed counts as attempt 1
            d = run_(1, prs=(), event="workflow_dispatch")
            d[0]["triggering_actor"] = {"login": "mallory"}
            if attempt is not None:
                d[0]["run_attempt"] = attempt
            self.assertFalse(bot.started_by_bot(d[0]), attempt)
            self.assertEqual(decide(FakeApi(runs=[d]), cfg=on)[0], "wait", attempt)
        h = run_(2, prs=(), event="workflow_dispatch", actor="mallory")   # human actor, attempt 1
        h[0]["run_attempt"] = 1
        self.assertFalse(bot.started_by_bot(h[0]))

    def test_human_dispatch_rerun_is_never_ok_even_by_the_bot(self):
        on = dict(CFG, accept_dispatch_runs=True)
        for trigger in ("mallory", "github-actions[bot]"):
            d = run_(1, prs=(), event="workflow_dispatch", actor="mallory")
            d[0]["triggering_actor"] = {"login": trigger}
            d[0]["run_attempt"] = 2
            self.assertFalse(bot.started_by_bot(d[0]), trigger)
            self.assertEqual(decide(FakeApi(runs=[d]), cfg=on)[0], "wait", trigger)
        # a re-run without actor info is not trusted either
        a = run_(2, prs=(), event="workflow_dispatch")
        a[0].pop("actor")
        a[0]["run_attempt"] = 3
        self.assertFalse(bot.started_by_bot(a[0]))

    def test_started_by_bot_documents_actor_semantics(self):
        doc = bot.started_by_bot.__doc__
        for word in ("actor", "triggering_actor", "run_attempt", "re-run"):
            self.assertIn(word, doc)

    def test_dispatch_human_actor_with_bot_triggering_actor_ignored(self):
        d = run_(1, prs=(), event="workflow_dispatch")
        d[0]["actor"] = {"login": "mallory"}
        d[0]["triggering_actor"] = {"login": "github-actions[bot]"}
        self.assertEqual(decide(FakeApi(runs=[d]), cfg=dict(CFG, accept_dispatch_runs=True))[0], "wait")

    def test_out_of_scope_pull_request_run_does_not_suppress_bot_dispatch(self):
        on = dict(CFG, accept_dispatch_runs=True)
        d = run_(1, wf=1, prs=(), event="workflow_dispatch", number=1)
        for kw in (dict(repo="fork/r"), dict(branch="other", prs=()), dict(prs=(8,), branch="other"),
                   dict(event="push", prs=())):
            bad = run_(2, wf=1, conclusion="failure", number=99, **kw)
            self.assertEqual(decide(FakeApi(runs=[bad, d]), cfg=on)[0], "merge", kw)
            self.assertEqual([r["id"] for r in bot.latest_runs([bad[0], d[0]], REPO, 7, "feat", True)], [1], kw)

    def test_dispatch_by_bot_counted_when_no_pull_request_run(self):
        d = run_(1, prs=(), event="workflow_dispatch", actor="github-actions[bot]")
        self.assertEqual(decide(FakeApi(runs=[d]), cfg=dict(CFG, accept_dispatch_runs=True))[0], "merge")

    def test_higher_dispatch_run_does_not_hide_failing_pull_request_run(self):
        on = dict(CFG, accept_dispatch_runs=True)
        bad = run_(1, wf=1, conclusion="failure")
        d = run_(2, wf=1, prs=(), event="workflow_dispatch", number=99)  # bot dispatch, higher run_number
        self.assertEqual(decide(FakeApi(runs=[bad, d]), cfg=on)[0], "refuse")
        self.assertEqual(decide(FakeApi(runs=[d, bad]), cfg=on)[0], "refuse")
        picked = bot.latest_runs([bad[0], d[0]], REPO, 7, "feat", True)
        self.assertEqual([r["id"] for r in picked], [1])
        # another workflow's dispatch run still counts (and its failure still blocks)
        other = run_(3, wf=2, conclusion="failure", prs=(), event="workflow_dispatch")
        self.assertEqual(decide(FakeApi(runs=[run_(1, wf=1), other]), cfg=on)[0], "refuse")

    def test_action_required_pr_run_ignored_dispatch_run_decides(self):
        on = dict(CFG, accept_dispatch_runs=True)
        parked = run_(1, wf=1, conclusion="action_required")
        parked[0]["conclusion"] = "action_required"
        d = run_(2, wf=1, prs=(), event="workflow_dispatch")
        self.assertEqual(decide(FakeApi(runs=[parked, d]), cfg=on)[0], "merge")
        bad = run_(2, wf=1, conclusion="failure", prs=(), event="workflow_dispatch")
        self.assertEqual(decide(FakeApi(runs=[parked, bad]), cfg=on)[0], "refuse")
        self.assertEqual([r["id"] for r in bot.latest_runs([parked[0], d[0]], REPO, 7, "feat", True)], [2])

    def test_action_required_alone_waits_not_refuses(self):
        parked = run_(1, conclusion="action_required")
        parked[0]["conclusion"] = "action_required"
        parked[1]["name"] = "other"  # no jobs in reality; never counts as a reported check
        for cfg in (CFG, dict(CFG, accept_dispatch_runs=True)):
            self.assertEqual(decide(FakeApi(runs=[parked]), cfg=cfg)[0], "wait")
        self.assertEqual(bot.latest_runs([parked[0]], REPO, 7, "feat"), [])

    def test_failed_pr_run_still_refuses_beside_action_required(self):
        bad = run_(1, wf=1, conclusion="failure")
        bad[0]["conclusion"] = "failure"
        parked = run_(2, wf=2, conclusion="action_required")
        parked[0]["conclusion"] = "action_required"
        self.assertEqual(decide(FakeApi(runs=[bad]))[0], "refuse")
        self.assertEqual(decide(FakeApi(runs=[bad, parked]))[0], "refuse")

    def test_failed_pr_run_then_newer_parked_run_same_workflow_refuses(self):
        bad = run_(1, wf=1, conclusion="failure")
        parked = run_(2, wf=1, conclusion="action_required")
        parked[0]["conclusion"] = "action_required"
        self.assertEqual(decide(FakeApi(runs=[bad, parked]))[0], "refuse")
        self.assertEqual(decide(FakeApi(runs=[parked, bad]))[0], "refuse")

    def test_cancelled_run_with_newer_parked_run_refuses_not_waits(self):
        old = run_(1, wf=1, conclusion="cancelled")
        parked = run_(2, wf=1, conclusion="action_required")
        parked[0]["conclusion"] = "action_required"
        self.assertFalse(bot.in_scope(parked[0], REPO, 7, "feat"))
        self.assertFalse(bot.superseded(old[0], [r for r in (old[0], parked[0]) if bot.in_scope(r, REPO, 7, "feat")]))
        self.assertEqual(decide(FakeApi(runs=[old, parked]))[0], "refuse")

    def test_flag_off_latest_run_selection_unchanged(self):
        old = run_(1, wf=1, conclusion="failure")
        new = run_(2, wf=1)  # a re-run of the pull_request workflow supersedes the failure, as before
        self.assertEqual(decide(FakeApi(runs=[old, new]))[0], "merge")
        d = run_(3, wf=1, prs=(), event="workflow_dispatch", number=99, conclusion="failure")
        self.assertEqual(decide(FakeApi(runs=[old, new, d]))[0], "merge")

    def test_env_only_flag(self):
        with mock.patch.object(bot, "run", return_value=[]) as m, \
             mock.patch.dict("os.environ", {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": REPO,
                                            "INPUT_ACCEPT_DISPATCH_RUNS": "true"}, clear=True), \
             mock.patch.object(bot, "Api"), mock.patch("builtins.open", mock.mock_open(read_data="{}")):
            bot.main(["--event-path", "e.json"])
            self.assertIs(m.call_args[0][2]["accept_dispatch_runs"], True)

    def test_cli_flag_and_env(self):
        for argv, want in ((["--accept-dispatch-runs", "true"], True), ([], False), (["--accept-dispatch-runs", "false"], False)):
            with mock.patch.object(bot, "run", return_value=[]) as m, \
                 mock.patch.dict("os.environ", {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": REPO}, clear=True), \
                 mock.patch.object(bot, "Api"), mock.patch("builtins.open", mock.mock_open(read_data="{}")):
                bot.main(argv + ["--event-path", "e.json"])
                self.assertIs(m.call_args[0][2]["accept_dispatch_runs"], want)

    def test_sha_query_requested(self):
        api = FakeApi()
        decide(api)
        self.assertTrue(any(p.endswith("/actions/runs?head_sha=abc") for p in api.gets))


class Pagination(unittest.TestCase):
    def test_paged_walks_pages_until_short_page(self):
        urls = []
        pages = {1: 100, 2: 100, 3: 3}

        class Resp:
            def __init__(self, data):
                self.data = data
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
            def read(self):
                return json.dumps(self.data).encode()

        def urlopen(req, timeout=None):
            urls.append(req.full_url)
            page = int(req.full_url.rsplit("page=", 1)[1])
            return Resp({"workflow_runs": [{"id": page * 1000 + i} for i in range(pages[page])]})

        api = bot.Api("t", REPO, base="https://x")
        with mock.patch.object(bot.urllib.request, "urlopen", urlopen):
            out = api.paged(f"/repos/{REPO}/actions/runs?head_sha=abc", "workflow_runs")
        self.assertEqual(len(out), 203)
        self.assertEqual(urls, [f"https://x/repos/{REPO}/actions/runs?head_sha=abc&per_page=100&page={n}"
                                for n in (1, 2, 3)])

    def test_paged_plain_list_without_query(self):
        calls = []
        api = bot.Api("t", REPO)
        api.get = lambda path: calls.append(path) or [1, 2]
        self.assertEqual(api.paged("/p"), [1, 2])
        self.assertEqual(calls, ["/p?per_page=100&page=1"])


class Sanitising(unittest.TestCase):
    def test_code_strips_backticks_and_mentions(self):
        c = bot.code("a`b @user\nx")
        self.assertEqual(c, "`ab user x`")

    def test_comment_neutralises_file_names(self):
        evil = "toolkit/`@team` x.py"
        api = FakeApi(files=[{"filename": evil}])
        bot.run(api, {"pull_request": {"number": 7}}, CFG, False)
        body = next(w for w in api.writes if w[0] == "POST")[2]["body"]
        self.assertNotIn("@", body)
        self.assertIn("`toolkit/team x.py`", body)


class Events(unittest.TestCase):
    def test_fork_ignored(self):
        pr = make_pr(head={"sha": "abc", "repo": {"full_name": "evil/r"}})
        api = FakeApi(pr=pr)
        self.assertEqual(decide(api)[0], "skip")
        res = bot.run(api, {"pull_request": {"number": 7}}, CFG, False)
        self.assertEqual(res[0]["decision"], "skip")
        self.assertEqual(api.writes, [])

    def test_deleted_fork_ignored(self):
        self.assertEqual(decide(pr=make_pr(head={"sha": "abc", "repo": None}))[0], "skip")

    def test_label_missing_skips_silently(self):
        api = FakeApi(pr=make_pr(labels=[]))
        res = bot.run(api, {"pull_request": {"number": 7}}, CFG, False)
        self.assertEqual(res[0]["decision"], "skip")
        self.assertEqual(api.writes, [])

    def test_workflow_run_finds_pr_by_head_sha(self):
        api = FakeApi()
        res = bot.run(api, {"workflow_run": {"head_sha": "abc"}}, CFG, False)
        self.assertEqual(res[0]["decision"], "merge")
        other = FakeApi()
        other.labelled = []   # nothing labelled either: no PR for this event at all
        res = bot.run(other, {"workflow_run": {"head_sha": "other"}}, CFG, False)
        self.assertEqual(res[0]["decision"], "skip")


class ZeroJobRuns(unittest.TestCase):
    """A parked run turned failed by GitHub has no jobs and lists other PRs; it never counts."""

    def zero(self, i, wf=1, branch="feat", prs=(7, 8)):
        r = run_(i, wf=wf, conclusion="failure", branch=branch, prs=prs)
        r[0]["conclusion"] = "failure"
        return r

    def api(self, runs, empty):
        api = FakeApi(runs=runs)
        for i in empty:
            api.jobs[i] = []
        return api

    def test_zero_job_failure_newer_than_green_dispatch_merges(self):
        on = dict(CFG, accept_dispatch_runs=True)
        green = run_(1, wf=1, prs=(), event="workflow_dispatch", branch="feat")
        stale = self.zero(2)
        self.assertEqual(decide(self.api([green, stale], [2]), cfg=on), ("merge", []))

    def test_zero_job_failure_on_main_branch_other_prs(self):
        on = dict(CFG, accept_dispatch_runs=True)
        green = run_(1, wf=1, prs=(), event="workflow_dispatch", branch="main")
        stale = self.zero(2, branch="main", prs=(391, 384))
        pr = make_pr(head={"sha": "abc", "ref": "main", "repo": {"full_name": REPO}})
        self.assertEqual(decide(self.api([green, stale], [2]), cfg=on, pr=pr), ("merge", []))

    def test_real_failed_run_with_jobs_still_refuses(self):
        on = dict(CFG, accept_dispatch_runs=True)
        green = run_(1, wf=1, prs=(), event="workflow_dispatch")
        bad = run_(2, wf=1, conclusion="failure")
        bad[0]["conclusion"] = "failure"
        d, r = decide(FakeApi(runs=[green, bad]), cfg=on)
        self.assertEqual(d, "refuse")
        self.assertIn("concluded", r[0])

    def test_other_zero_job_conclusions_are_not_dropped(self):
        # startup_failure / cancelled / timed_out with 0 jobs next to an older green run: refuse like main
        for concl in ("startup_failure", "cancelled", "timed_out"):
            green = run_(1, wf=1)
            odd = self.zero(2, prs=(7,))
            odd[0]["conclusion"] = concl
            d, _ = decide(self.api([green, odd], [2]))
            self.assertNotEqual(d, "merge", concl)
            self.assertEqual(d, "refuse", concl) if concl != "cancelled" else None

    def test_zero_job_startup_failure_alone_refuses(self):
        odd = self.zero(1, prs=(7,))
        odd[0]["conclusion"] = "startup_failure"
        self.assertEqual(decide(self.api([odd], [1]))[0], "refuse")

    def test_queued_or_running_zero_job_pr_run_waits(self):
        on = dict(CFG, accept_dispatch_runs=True)
        for status in ("queued", "in_progress"):
            green = run_(1, wf=1, prs=(), event="workflow_dispatch", branch="feat")
            pending = run_(2, wf=1, status=status, prs=(7,))
            for concl in (None, "failure"):  # "failure" on an unfinished run is odd data: still never dropped
                pending[0]["conclusion"] = concl
                d, _ = decide(self.api([green, pending], [2]), cfg=on)
                self.assertEqual(d, "wait", (status, concl))

    def test_zero_job_failed_dispatch_run_is_not_dropped(self):
        on = dict(CFG, accept_dispatch_runs=True)
        green = run_(1, wf=1, prs=(), event="workflow_dispatch", branch="feat")
        bad = run_(2, wf=1, prs=(), event="workflow_dispatch", branch="feat")
        bad[0]["conclusion"] = "failure"
        d, _ = decide(self.api([green, bad], [2]), cfg=on)
        self.assertNotEqual(d, "merge")

    def test_out_of_scope_zero_job_failure_is_not_dropped_or_fetched(self):
        # another repository's run: not in scope, so its jobs are never read (the in_scope guard)
        other = self.zero(2, prs=(7,))
        other[0]["head_repository"] = {"full_name": "someone/else"}
        api = self.api([run_(1, wf=1), other], [2])
        decide(api)
        self.assertFalse(any(g.endswith("/runs/2/jobs") for g in api.gets))

    def test_zero_job_run_alone_waits(self):
        d, r = decide(self.api([self.zero(1)], [1]))
        self.assertEqual((d, len(r)), ("wait", 1))

    def test_jobs_read_once_per_run_and_only_for_unsuccessful_runs(self):
        ok = run_(1, wf=1)
        stale = self.zero(2, wf=2)
        api = self.api([ok, stale], [2])
        decide(api, cfg=dict(CFG, required_checks=["build"]))
        self.assertEqual(sum(g.endswith("/runs/1/jobs") for g in api.gets), 1)
        self.assertEqual(sum(g.endswith("/runs/2/jobs") for g in api.gets), 1)


class Sweep(unittest.TestCase):
    def test_schedule_event_sweeps_labelled_prs(self):
        api = FakeApi()
        res = bot.run(api, {"schedule": "*/15 * * * *"}, CFG, False)
        self.assertEqual([(r["pr"], r["decision"]) for r in res], [(7, "merge")])
        self.assertTrue(any("labels=merge%3Aready" in g for g in api.gets))
        self.assertTrue(any(w[0] == "PUT" for w in api.writes))

    def test_dispatch_without_pr_sweeps_every_labelled_pr(self):
        # the wake dispatches the bot without `pr` (one pending slot per concurrency group): it must cover all labelled PRs
        api = FakeApi()
        api.labelled = [{"number": 7, "pull_request": {}}, {"number": 8, "pull_request": {}}, {"number": 9}]
        res = bot.run(api, {"inputs": {}}, CFG, False)
        self.assertEqual(len(res), 2)
        self.assertTrue(any("labels=merge%3Aready" in g for g in api.gets))

    def test_sweep_skips_plain_issues_and_empty_is_skip(self):
        api = FakeApi()
        api.labelled = [{"number": 9}]
        res = bot.run(api, {"inputs": None}, CFG, False)
        self.assertEqual(res[0]["decision"], "skip")
        self.assertEqual(api.writes, [])

    def test_dispatch_input_pr_checks_only_that_pr(self):
        api = FakeApi()
        res = bot.run(api, {"inputs": {"pr": "7"}}, CFG, True)
        self.assertEqual(res[0]["decision"], "merge")
        self.assertEqual([r["pr"] for r in res], [7])   # the input PR is also the whole labelled set here

    def test_dispatch_input_pr_must_be_digits(self):
        for bad in ("7/../x", "+7", "7_0", "\u0667", "\u00b2", "1234567890", "-1", "7 8"):
            with self.assertRaises(ValueError, msg=bad):
                bot.find_prs(FakeApi(), {"inputs": {"pr": bad}})

    def test_sweep_error_on_one_pr_exits_zero_but_all_failing_exits_one(self):
        import io, json as _j, contextlib, tempfile
        def go(runs_fail):
            api = FakeApi()
            api.labelled = [{"number": 7, "pull_request": {}}, {"number": 9, "pull_request": {}}]
            orig_get = api.get
            def get(path):
                if path.endswith("/pulls/9") or (runs_fail and path.endswith("/pulls/7")):
                    raise RuntimeError("boom")
                return orig_get(path)
            api.get = get
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
                _j.dump({"schedule": "x"}, f)
            env = {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": REPO}
            with mock.patch.dict(os.environ, env), mock.patch.object(bot, "Api", lambda *a, **k: api), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return bot.main(["--event-path", f.name, "--required-checks", "build", "--target-branches", "batch/*",
                                 "--dry-run"])
        self.assertEqual(go(False), 0)
        self.assertEqual(go(True), 1)

    def test_dispatch_with_pr_still_judges_that_pr_when_the_label_listing_fails(self):
        api = FakeApi()
        orig_paged = api.paged
        def paged(path, key=None):
            if "labels=" in path:
                raise bot.ApiError(500, "boom")
            return orig_paged(path, key)
        api.paged = paged
        err = io.StringIO()
        with redirect_stderr(err):
            res = bot.run(api, {"inputs": {"pr": "7"}}, CFG, True)
        self.assertEqual([(r["pr"], r["decision"]) for r in res], [(7, "merge")])
        self.assertIn("could not list", err.getvalue())

    def test_sweep_waiting_pr_stays_silent(self):
        api = FakeApi(runs=[run_(1, status="in_progress")])
        res = bot.run(api, {"schedule": "x"}, CFG, False)
        self.assertEqual(res[0]["decision"], "wait")
        self.assertEqual(api.writes, [])


class Writes(unittest.TestCase):
    EVENT = {"pull_request": {"number": 7}}

    def test_merge_uses_sha_and_squash_then_dispatch(self):
        api = FakeApi()
        bot.run(api, self.EVENT, CFG, False)
        self.assertEqual([w[0] for w in api.writes], ["PUT", "POST"])
        method, path, body = api.writes[0]
        self.assertTrue(path.endswith("/pulls/7/merge"))
        self.assertEqual(body, {"merge_method": "squash", "sha": "abc"})
        self.assertTrue(api.writes[1][1].endswith("/actions/workflows/post.yml/dispatches"))
        self.assertEqual(api.writes[1][2], {"ref": "batch/x"})

    def test_dispatch_only_after_merge_and_not_on_failed_merge(self):
        api = FakeApi()
        order = []
        def req(method, path, body=None):
            order.append(method)
            if method == "PUT":
                raise bot.ApiError(409, "sha changed")
            return {}
        api.request = req
        res = bot.run(api, self.EVENT, CFG, False)
        self.assertEqual(res[0]["decision"], "error")
        self.assertEqual(order, ["PUT"])

    def test_no_dispatch_on_refusal(self):
        api = FakeApi(runs=[run_(1, conclusion="failure")])
        bot.run(api, self.EVENT, CFG, False)
        self.assertFalse(any("dispatches" in w[1] or w[0] == "PUT" for w in api.writes))

    def test_refusal_comments_with_footer_and_removes_label(self):
        api = FakeApi(runs=[run_(1, conclusion="failure")])
        bot.run(api, self.EVENT, CFG, False)
        (m1, p1, _), (m2, p2, b2) = api.writes
        self.assertEqual((m1, m2), ("DELETE", "POST"))
        self.assertTrue(p2.endswith("/issues/7/comments"))
        self.assertTrue(b2["body"].endswith(bot.FOOTER))
        self.assertIn("concluded `failure`", b2["body"])
        self.assertTrue(p1.endswith("/labels/merge%3Aready"))

    def test_failing_label_removal_posts_no_comment(self):
        api = FakeApi(runs=[run_(1, conclusion="failure")])
        def req(method, path, body=None):
            api.writes.append((method, path, body))
            if method == "DELETE":
                raise bot.ApiError(403, "forbidden")
            return {}
        api.request = req
        res = bot.run(api, self.EVENT, CFG, False)
        self.assertEqual(res[0]["decision"], "error")
        self.assertEqual([w[0] for w in api.writes], ["DELETE"])

    def test_label_already_gone_still_comments(self):
        api = FakeApi(runs=[run_(1, conclusion="failure")])
        def req(method, path, body=None):
            api.writes.append((method, path, body))
            if method == "DELETE":
                raise bot.ApiError(404, "gone")
            return {}
        api.request = req
        bot.run(api, self.EVENT, CFG, False)
        self.assertEqual([w[0] for w in api.writes], ["DELETE", "POST"])

    def test_wait_is_silent_and_keeps_label(self):
        for runs in ([run_(1, status="queued")], [], [run_(1, name="other", status="in_progress")]):
            api = FakeApi(runs=runs)
            res = bot.run(api, self.EVENT, CFG, False)
            self.assertEqual(res[0]["decision"], "wait")
            self.assertEqual(api.writes, [])

    def test_head_changed_before_merge_does_not_merge(self):
        api = FakeApi()
        api.fresh = make_pr(head={"sha": "new", "repo": {"full_name": REPO}})
        res = bot.run(api, self.EVENT, CFG, False)
        self.assertEqual(res[0]["decision"], "refuse")
        self.assertFalse(any(w[0] == "PUT" for w in api.writes))

    def test_base_changed_before_merge_does_not_merge(self):
        api = FakeApi()
        api.fresh = make_pr(base={"ref": "main", "repo": {"full_name": REPO}})
        bot.run(api, self.EVENT, CFG, False)
        self.assertFalse(any(w[0] == "PUT" for w in api.writes))

    def test_label_removed_or_draft_before_merge_refuses_with_comment(self):
        for fresh in (make_pr(labels=[]), make_pr(draft=True)):
            api = FakeApi()
            api.fresh = fresh
            res = bot.run(api, self.EVENT, CFG, False)
            self.assertEqual(res[0]["decision"], "refuse")
            self.assertEqual([w[0] for w in api.writes], ["DELETE", "POST"])

    def test_dispatch_failure_after_merge_is_merged_with_warning(self):
        api = FakeApi()
        def req(method, path, body=None):
            api.writes.append((method, path, body))
            if method == "POST":
                raise bot.ApiError(404, "no workflow")
            return {}
        api.request = req
        err = io.StringIO()
        with redirect_stderr(err):
            res = bot.run(api, self.EVENT, CFG, False)
        self.assertEqual(res[0]["decision"], "merged")
        self.assertIn("dispatching", res[0]["reasons"][0])
        self.assertIn("warning", err.getvalue())

    def test_dispatch_failure_exit_code_zero(self):
        import os, tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(self.EVENT, f)
        self.addCleanup(os.unlink, f.name)
        res = [{"pr": 7, "decision": "merged", "reasons": ["w"], "dry_run": False}]
        env = {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": REPO}
        with mock.patch.dict(os.environ, env), mock.patch.object(bot, "run", lambda *a: res), \
                redirect_stderr(io.StringIO()), mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(bot.main(["--event-path", f.name]), 0)
            res[0]["decision"] = "error"
            self.assertEqual(bot.main(["--event-path", f.name]), 1)

    def test_non_api_exception_isolated_per_pr(self):
        api = FakeApi()
        bot.find_prs = lambda a, e: [make_pr(number=7), make_pr(number=8)]
        self.addCleanup(lambda: setattr(bot, "find_prs", orig))
        def ev(a, pr, cfg):
            if pr["number"] == 7:
                raise KeyError("boom")
            return "skip", ["x"]
        with mock.patch.object(bot, "evaluate", ev):
            res = bot.run(api, self.EVENT, CFG, False)
        self.assertEqual([r["decision"] for r in res], ["error", "skip"])
        self.assertIn("KeyError", res[0]["reasons"][0])

    def test_closed_pr_skipped_without_writes(self):
        api = FakeApi(pr=make_pr(state="closed"))
        res = bot.run(api, self.EVENT, CFG, False)
        self.assertEqual(res[0]["decision"], "skip")
        self.assertEqual(api.writes, [])

    def test_label_removal_404_tolerated(self):
        api = FakeApi(runs=[run_(1, conclusion="failure")])
        calls = []
        def req(method, path, body=None):
            calls.append(method)
            if method == "DELETE":
                raise bot.ApiError(404, "no label")
            return {}
        api.request = req
        res = bot.run(api, self.EVENT, CFG, False)
        self.assertEqual(res[0]["decision"], "refuse")
        self.assertEqual(calls, ["DELETE", "POST"])

    def test_error_on_one_pr_does_not_stop_others(self):
        api = FakeApi()
        prs = [make_pr(number=7), make_pr(number=8)]
        bot.find_prs = lambda a, e: prs
        self.addCleanup(lambda: setattr(bot, "find_prs", orig))
        seen = []
        def ev(a, pr, cfg):
            seen.append(pr["number"])
            if pr["number"] == 7:
                raise bot.ApiError(500, "boom")
            return "skip", ["x"]
        orig_ev = bot.evaluate
        bot.evaluate = ev
        self.addCleanup(lambda: setattr(bot, "evaluate", orig_ev))
        res = bot.run(api, self.EVENT, CFG, False)
        self.assertEqual(seen, [7, 8])
        self.assertEqual([r["decision"] for r in res], ["error", "skip"])

    def test_dry_run_does_no_writes(self):
        for runs in (None, [run_(1, conclusion="failure")]):
            api = FakeApi(runs=runs, dry_run=True)  # FakeApi asserts on any write
            res = bot.run(api, self.EVENT, CFG, True)
            self.assertEqual(api.writes, [])
            self.assertIn(res[0]["decision"], ("merge", "refuse"))

    def test_real_api_blocks_writes_in_dry_run(self):
        with self.assertRaises(RuntimeError):
            bot.Api("t", REPO, dry_run=True).request("PUT", "/x")

    def test_split_list(self):
        self.assertEqual(bot.split_list("a, b\nc,,"), ["a", "b", "c"])


class MergeMethods(unittest.TestCase):
    RULE = {"base": "batch/*", "head": "main", "method": "merge"}

    def test_pick_matches_base_and_head(self):
        self.assertEqual(bot.pick_merge_method([self.RULE], "batch/x", "main"), "merge")

    def test_pick_default_squash_without_rules(self):
        self.assertEqual(bot.pick_merge_method([], "batch/x", "main"), "squash")

    def test_pick_non_matching_is_squash(self):
        self.assertEqual(bot.pick_merge_method([self.RULE], "batch/x", "feat"), "squash")
        self.assertEqual(bot.pick_merge_method([self.RULE], "other", "main"), "squash")

    def test_pick_first_rule_wins(self):
        rules = [{"base": "batch/*", "head": "*", "method": "squash"}, self.RULE]
        self.assertEqual(bot.pick_merge_method(rules, "batch/x", "main"), "squash")
        self.assertEqual(bot.pick_merge_method(list(reversed(rules)), "batch/x", "main"), "merge")

    def test_parse_valid_and_empty(self):
        self.assertEqual(bot.parse_merge_methods(json.dumps([self.RULE])), [self.RULE])
        self.assertEqual(bot.parse_merge_methods(""), [])
        self.assertEqual(bot.parse_merge_methods(None), [])
        self.assertEqual(bot.parse_merge_methods("  \n"), [])

    BAD = ["not json", "{}", '"merge"', "[1]", '["x"]',
           '[{"base":"a","head":"b"}]', '[{"base":"a","method":"merge"}]', '[{"head":"a","method":"merge"}]',
           '[{"base":1,"head":"b","method":"merge"}]', '[{"base":"a","head":"b","method":null}]',
           '[{"base":"a","head":"b","method":"rebase"}]', '[{"base":"a","head":"b","method":"Squash"}]',
           '[{"base":"a","head":"b","method":"fast-forward"}]']

    def test_parse_refuses_bad_input(self):
        for v in self.BAD:
            with self.subTest(v=v), self.assertRaises(ValueError):
                bot.parse_merge_methods(v)

    def test_main_exits_2_before_api(self):
        import os, tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"pull_request": {"number": 7}}, f)
        self.addCleanup(os.unlink, f.name)
        env = {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": REPO}
        for v in self.BAD:
            with self.subTest(v=v), mock.patch.dict(os.environ, env), \
                    mock.patch.object(bot, "Api", side_effect=AssertionError("API touched")), \
                    mock.patch.object(bot, "run", side_effect=AssertionError("run called")):
                err = io.StringIO()
                with redirect_stderr(err):
                    self.assertEqual(bot.main(["--event-path", f.name, "--merge-methods", v]), 2)
                self.assertIn("merge_methods", err.getvalue())
        with mock.patch.dict(os.environ, dict(env, INPUT_MERGE_METHODS='[{"base":"a","head":"b","method":"rebase"}]')), \
                redirect_stderr(io.StringIO()):
            self.assertEqual(bot.main(["--event-path", f.name]), 2)

    def test_main_passes_parsed_rules_to_cfg(self):
        import os, tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"pull_request": {"number": 7}}, f)
        self.addCleanup(os.unlink, f.name)
        seen = []
        env = {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": REPO, "INPUT_MERGE_METHODS": json.dumps([self.RULE])}
        with mock.patch.dict(os.environ, env), mock.patch.object(bot, "run", lambda a, e, c, d: seen.append(c) or []):
            bot.main(["--event-path", f.name])
            bot.main(["--event-path", f.name, "--merge-methods", ""])
        self.assertEqual([c["merge_methods"] for c in seen], [[self.RULE], []])

    def put_body(self, rules, head="main", base="batch/x"):
        pr = make_pr(base={"ref": base, "repo": {"full_name": REPO}},
                     head={"sha": "abc", "ref": head, "repo": {"full_name": REPO}})
        api = FakeApi(pr=pr)
        res = bot.run(api, {"pull_request": {"number": 7}}, dict(CFG, merge_methods=rules), False)
        self.assertEqual(res[0]["decision"], "merge")
        method, path, body = api.writes[0]
        self.assertEqual((method, path), ("PUT", f"/repos/{REPO}/pulls/7/merge"))
        return body

    def test_put_body_uses_matching_rule(self):
        self.assertEqual(self.put_body([self.RULE]), {"merge_method": "merge", "sha": "abc"})

    def test_put_body_squash_when_no_match_or_no_rules(self):
        self.assertEqual(self.put_body([self.RULE], head="feat"), {"merge_method": "squash", "sha": "abc"})
        self.assertEqual(self.put_body([]), {"merge_method": "squash", "sha": "abc"})

    def test_method_uses_fresh_head_ref(self):
        api = FakeApi()  # event PR head ref "feat"
        api.fresh = make_pr(head={"sha": "abc", "ref": "main", "repo": {"full_name": REPO}})
        bot.run(api, {"pull_request": {"number": 7}}, dict(CFG, merge_methods=[self.RULE]), False)
        self.assertEqual(api.writes[0][2]["merge_method"], "merge")


class CloseIssues(unittest.TestCase):
    EVENT = {"pull_request": {"number": 7}}

    def api(self, body, head_ref="claude/fix-5-x", base="batch/x", issues=None):
        api = FakeApi(pr=make_pr(body=body, base={"ref": base, "repo": {"full_name": REPO}},
                                 head={"sha": "abc", "ref": head_ref, "repo": {"full_name": REPO}}))
        api.issues = {5: {"state": "open"}, 6: {"state": "open"}} if issues is None else issues
        return api

    def closed(self, api):
        return [int(w[1].rsplit("/", 1)[1]) for w in api.writes if w[0] == "PATCH"]

    def test_parses_closing_keywords(self):
        self.assertEqual(bot.closing_issues("Closes #5\nfixes #6, Resolves: #7 and closes #5"), [5, 6, 7])
        self.assertEqual(bot.closing_issues("Refs #9, see #10, o/r#11, Closes o/r#12, <!-- Closes #13 -->"), [])
        self.assertEqual(bot.closing_issues(None), [])
        for body in ("```\nCloses #5\n```", "~~~\nCloses #5\n~~~", "`Closes #6`", "> Closes #7", "  > Fixes #7",
                     "Closes\n#17", "issue-closes #19", "```\nunterminated\nCloses #5"):
            self.assertEqual(bot.closing_issues(body), [], body)
        self.assertEqual(bot.closing_issues("```\nx\n```\nCloses #8, `code`\n> Fixes #9"), [8])
        self.assertEqual(bot.closing_issues("unfixes #4, Closes#4"), [])
        self.assertEqual(bot.closing_issues("Example:\n\n    Closes #5\n\twith tab Fixes #6\nCloses #7"), [7])

    def test_indented_lines_continuing_a_list_or_paragraph_still_count(self):
        for body in ("- item\n    Closes #5", "- item\n\n    Closes #5", "1. item\n    Closes #5", "* a\n    - b\n        Closes #5",
                     "text\n    Closes #5", "text\n\tCloses #5"):
            self.assertEqual(bot.closing_issues(body), [5], body)
        self.assertEqual(bot.closing_issues("    Closes #5"), [])
        self.assertEqual(bot.closing_issues("para\n\n    Closes #5\n    Fixes #6\n\n    more\nCloses #7"), [7])
        self.assertEqual(bot.closing_issues("- item\n\npara\n\n    Closes #5"), [])

    def test_closes_named_issues_with_a_comment_linking_the_pr(self):
        api = self.api("Closes #5\n\nResolves #6")
        res = bot.run(api, self.EVENT, CFG, False)
        self.assertEqual(res[0]["decision"], "merge")
        self.assertEqual(self.closed(api), [5, 6])
        comment = next(w for w in api.writes if w[1].endswith("/issues/5/comments"))
        self.assertIn(f"https://github.com/{REPO}/pull/7", comment[2]["body"])
        self.assertEqual(next(w for w in api.writes if w[0] == "PATCH")[2], {"state": "closed", "state_reason": "completed"})
        order = [w[0] for w in api.writes]
        self.assertLess(order.index("PUT"), order.index("PATCH"))   # only after the merge

    def test_only_for_claude_prs_into_batch(self):
        for head, base in (("feat", "batch/x"), ("claude/fix-5-x", "rc/2026-12-10")):
            api = self.api("Closes #5", head_ref=head, base=base)
            bot.run(api, self.EVENT, dict(CFG, target_branches=["batch/*", "rc/*"]), False)
            self.assertEqual(self.closed(api), [], (head, base))

    def test_skips_closed_issues_prs_missing_issues_and_the_pr_itself(self):
        api = self.api("Closes #5 Closes #6 Closes #7 Closes #8 Closes #9", issues={
            5: {"state": "closed"}, 6: {"state": "open", "pull_request": {"url": "x"}}, 7: {"state": "open"},
            8: {"state": "open"}})
        res = bot.run(api, self.EVENT, CFG, False)
        self.assertEqual(self.closed(api), [8])
        self.assertEqual(res[0]["decision"], "merge")   # a missing #9 (404) is no warning

    def test_failure_to_close_is_a_warning_not_a_failed_merge(self):
        api = self.api("Closes #5 Closes #6")
        real = api.request
        def flaky(method, path, body=None):
            if method == "PATCH" and path.endswith("/issues/5"):
                raise bot.ApiError(403, "no")
            return real(method, path, body)
        api.request = flaky
        with redirect_stderr(io.StringIO()):
            res = bot.run(api, self.EVENT, CFG, False)
        self.assertEqual(res[0]["decision"], "merged")
        self.assertIn("#5", res[0]["reasons"][0])
        self.assertIn(6, self.closed(api))

    def test_dry_run_closes_nothing(self):
        api = self.api("Closes #5")
        api.dry_run = True
        bot.run(api, self.EVENT, CFG, True)
        self.assertEqual(api.writes, [])


class CancelledSuperseded(unittest.TestCase):
    def cancelled(self, i, **kw):
        r, j = run_(i, conclusion="cancelled", **kw)
        r["conclusion"] = "cancelled"
        return r, j

    ACCEPT = dict(CFG, accept_dispatch_runs=True)

    def test_cancelled_run_replaced_by_a_newer_in_scope_pr_run_waits(self):
        newer = run_(2, status="in_progress")
        d, r = decide(FakeApi(runs=[self.cancelled(1), newer]))
        self.assertEqual(d, "wait")

    def test_cancelled_pr_run_replaced_by_a_dispatch_run_in_progress_waits(self):
        newer = run_(2, status="in_progress", event="workflow_dispatch", prs=())
        d, r = decide(FakeApi(runs=[self.cancelled(1), newer]), self.ACCEPT)
        self.assertEqual(d, "wait")
        self.assertIn("still", r[0])  # the dispatch run is judged

    def test_cancelled_pr_run_replaced_by_a_completed_success_dispatch_run_passes(self):
        newer = run_(2, event="workflow_dispatch", prs=())
        self.assertEqual(decide(FakeApi(runs=[self.cancelled(1), newer]), self.ACCEPT)[0], "merge")

    def test_cancelled_pr_run_replaced_by_a_failed_dispatch_run_refuses(self):
        newer = run_(2, conclusion="failure", event="workflow_dispatch", prs=())
        d, r = decide(FakeApi(runs=[self.cancelled(1), newer]), self.ACCEPT)
        self.assertEqual(d, "refuse")
        self.assertIn("failure", r[0])

    def test_dispatch_run_not_accepted_cannot_replace_a_cancelled_run(self):
        # never wait for a run the bot would not read: refuse visibly, as before
        newer = run_(2, status="in_progress", event="workflow_dispatch", prs=())
        self.assertEqual(decide(FakeApi(runs=[self.cancelled(1), newer]))[0], "refuse")

    def test_dispatch_run_older_than_a_cancelled_pr_run_does_not_replace_it(self):
        old = run_(1, event="workflow_dispatch", prs=())
        self.assertEqual(decide(FakeApi(runs=[old, self.cancelled(2)]), self.ACCEPT)[0], "refuse")

    def test_dispatch_run_still_never_hides_a_live_pr_run(self):
        pr_run = run_(1, conclusion="failure")
        self.assertEqual(decide(FakeApi(runs=[pr_run, run_(2, event="workflow_dispatch", prs=())]), self.ACCEPT)[0], "refuse")

    def test_cancelled_run_with_nothing_newer_still_refuses(self):
        self.assertEqual(decide(FakeApi(runs=[self.cancelled(1)]))[0], "refuse")

    def test_cancelled_run_of_another_workflow_is_not_superseded(self):
        self.assertEqual(decide(FakeApi(runs=[self.cancelled(1, wf=1), run_(2, wf=2, name="other")]))[0], "refuse")

    def test_a_successful_newer_run_decides(self):
        self.assertEqual(decide(FakeApi(runs=[self.cancelled(1), run_(2)]))[0], "merge")

    def test_a_cancelled_newest_run_is_not_superseded(self):
        self.assertEqual(decide(FakeApi(runs=[run_(1), self.cancelled(2)]))[0], "refuse")


class MultiApi(FakeApi):
    """Several open merge:ready PRs, each with its own head sha and runs. specs: {number: (runs, files)}; all PRs target batch/x."""

    def __init__(self, specs, labelled=None, unlabelled=()):
        self.specs, self.unlabelled = specs, set(unlabelled)
        runs = [r for rs, _ in specs.values() for r in rs]
        super().__init__(runs=runs)
        self.prs = {n: make_pr(number=n, head={"sha": f"sha{n}", "ref": f"feat{n}", "repo": {"full_name": REPO}},
                               labels=[] if n in self.unlabelled else [{"name": "merge:ready"}]) for n in specs}
        self.labelled = [{"number": n, "pull_request": {}} for n in (labelled if labelled is not None else specs)
                         if n not in self.unlabelled]

    def get(self, path):
        m = re.fullmatch(rf"/repos/{REPO}/pulls/(\d+)", path)
        if m:
            self.gets.append(path)
            return self.prs[int(m.group(1))]
        return super().get(path)

    def paged(self, path, key=None):
        m = re.search(r"head_sha=sha(\d+)$", path)
        if m:
            self.gets.append(path)
            return [r for r, _ in self.specs[int(m.group(1))][0]]
        m = re.fullmatch(rf"/repos/{REPO}/pulls/(\d+)/files", path)
        if m:
            self.gets.append(path)
            return self.specs[int(m.group(1))][1]
        if "pulls?state=open" in path:
            self.gets.append(path)
            return list(self.prs.values())
        return super().paged(path, key)


def green(n, **kw):
    """(runs, files) for PR n: one green `build` run in scope (ids unique per PR)."""
    return ([run_(n, prs=(n,), branch=f"feat{n}", **kw)], [{"filename": "src/a.py"}])


class EveryRunSweeps(unittest.TestCase):
    """All bot runs share one concurrency group (one running + ONE pending run; a newer run replaces the pending one),
    so a narrow run must cover every labelled PR or a green PR waits for the next wake."""

    def go(self, event, specs=None, **kw):
        api = MultiApi(specs or {7: green(7), 8: green(8), 9: green(9)}, **kw)
        return api, bot.run(api, event, CFG, False)

    def merged(self, res):
        return sorted(r["pr"] for r in res if r["decision"] == "merge")

    def test_each_event_kind_evaluates_every_labelled_pr(self):
        events = {"workflow_run": {"workflow_run": {"head_sha": "sha7"}}, "labeled": {"pull_request": {"number": 7}},
                  "schedule": {"schedule": "x"}, "dispatch": {"inputs": {}}, "dispatch_pr": {"inputs": {"pr": "7"}}}
        for name, event in events.items():
            api, res = self.go(event)
            self.assertEqual([r["pr"] for r in res], [7, 8, 9], name)
            self.assertEqual(self.merged(res), [7, 8, 9], name)

    def test_narrow_workflow_run_does_not_strand_a_green_pr(self):
        # the lost wake: the surviving run is for PR 9's checks, PR 8 was green and labelled the whole time
        api, res = self.go({"workflow_run": {"head_sha": "sha9"}})
        self.assertIn(8, [r["pr"] for r in res])
        self.assertEqual([r["pr"] for r in res][0], 9)   # the event's own PR comes first

    def test_event_pr_and_sweep_are_deduplicated(self):
        api, res = self.go({"pull_request": {"number": 8}})
        self.assertEqual(sorted(r["pr"] for r in res), [7, 8, 9])
        with_api = MultiApi({7: green(7), 8: green(8), 9: green(9)})
        bot.find_prs(with_api, {"pull_request": {"number": 8}})
        self.assertEqual(with_api.gets.count(f"/repos/{REPO}/pulls/8"), 1)   # read once for event and sweep together
        self.assertEqual(sum(1 for w in api.writes if w[0] == "PUT" and w[1].endswith("/pulls/8/merge")), 1)

    def test_event_pr_without_label_is_skipped_and_sweep_still_runs(self):
        api, res = self.go({"workflow_run": {"head_sha": "sha7"}}, unlabelled=(7,))
        self.assertEqual([(r["pr"], r["decision"]) for r in res], [(7, "skip"), (8, "merge"), (9, "merge")])

    def test_one_failing_pr_does_not_stop_the_others(self):
        specs = {7: green(7), 8: green(8), 9: green(9)}
        api = MultiApi(specs)
        real = api.get
        def get(path):
            if path == f"/repos/{REPO}/pulls/8":
                raise RuntimeError("boom")
            return real(path)
        api.get = get
        res = bot.run(api, {"workflow_run": {"head_sha": "sha7"}}, CFG, False)
        self.assertEqual({r["pr"]: r["decision"] for r in res}, {7: "merge", 8: "error", 9: "merge"})
        self.assertTrue([r for r in res if r["pr"] == 8][0]["sweep_only"])

    def test_waiting_swept_pr_stays_silent_and_failing_one_is_refused_label_first(self):
        specs = {7: green(7), 8: ([run_(8, prs=(8,), branch="feat8", status="in_progress")], [{"filename": "a"}]),
                 9: green(9, conclusion="failure")}
        api, res = self.go({"workflow_run": {"head_sha": "sha7"}}, specs)
        self.assertEqual({r["pr"]: r["decision"] for r in res}, {7: "merge", 8: "wait", 9: "refuse"})
        self.assertFalse([w for w in api.writes if "/issues/8/" in w[1] or "/pulls/8/" in w[1]])
        w9 = [w[0] for w in api.writes if "/issues/9/" in w[1]]
        self.assertEqual(w9, ["DELETE", "POST"])   # label removed before the comment

    def test_cap_keeps_event_pr_and_warns_visibly(self):
        specs = {n: green(n) for n in range(1, 8)}
        api = MultiApi(specs)
        err = io.StringIO()
        with redirect_stderr(err):
            prs = bot.find_prs(api, {"workflow_run": {"head_sha": "sha7"}}, max_prs=4)
        self.assertEqual([p["number"] for p in prs], [7, 1, 2, 3])
        self.assertIn("::warning::", err.getvalue())
        self.assertIn("#4", err.getvalue())
        self.assertNotIn("/pulls/5", " ".join(api.gets))   # cut PRs are not even read: the API cost is bounded
        self.assertEqual(bot.MAX_PRS, 25)

    def test_under_the_cap_no_warning(self):
        err = io.StringIO()
        with redirect_stderr(err):
            bot.find_prs(MultiApi({7: green(7), 8: green(8)}), {"inputs": {}})
        self.assertEqual(err.getvalue(), "")

    def test_listing_failure_is_a_warning_for_an_event_run_but_fatal_for_a_pure_sweep(self):
        api = MultiApi({7: green(7)})
        real = api.paged
        def paged(path, key=None):
            if "/issues?" in path:
                raise bot.ApiError(500, "x")
            return real(path, key)
        api.paged = paged
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual([p["number"] for p in bot.find_prs(api, {"pull_request": {"number": 7}})], [7])
        self.assertIn("could not list", err.getvalue())
        with self.assertRaises(bot.ApiError):
            bot.find_prs(api, {"schedule": "x"})

    def test_event_run_fails_for_its_own_pr_but_not_for_a_swept_in_one(self):
        def go(broken):
            api = MultiApi({7: green(7), 8: green(8)})
            real = api.get
            def get(path):
                if path == f"/repos/{REPO}/pulls/{broken}":
                    raise RuntimeError("boom")
                return real(path)
            api.get = get
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
                json.dump({"workflow_run": {"head_sha": "sha7"}}, f)
            env = {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": REPO}
            with mock.patch.dict(os.environ, env), mock.patch.object(bot, "Api", lambda *a, **k: api), \
                    redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                return bot.main(["--event-path", f.name, "--required-checks", "build", "--target-branches", "batch/*",
                                 "--dry-run"])
        self.assertEqual(go(8), 0)   # PR 8 only swept in
        self.assertEqual(go(7), 1)   # the event's own PR


class SweptInOtherBase(unittest.TestCase):
    """#196: a PR only swept in (not named by the event) whose base is outside target_branches belongs to another bot."""

    def go(self, event, base="next"):
        api = MultiApi({7: green(7), 8: green(8)})
        api.prs[8]["base"] = {"ref": base, "repo": {"full_name": REPO}}
        return api, bot.run(api, event, CFG, False)

    def test_swept_in_pr_on_next_is_skipped_label_kept_no_comment(self):
        api, res = self.go({"workflow_run": {"head_sha": "sha7"}})
        self.assertEqual({r["pr"]: r["decision"] for r in res}, {7: "merge", 8: "skip"})
        self.assertFalse([w for w in api.writes if "/issues/8/" in w[1] or "/pulls/8/" in w[1]])
        self.assertNotIn(f"/repos/{REPO}/pulls/8/files", " ".join(api.gets))   # nothing else was read for it

    def test_swept_in_pr_on_main_is_skipped_too(self):
        api, res = self.go({"schedule": "x"}, base="main")
        self.assertEqual({r["pr"]: r["decision"] for r in res}, {7: "merge", 8: "skip"})
        self.assertFalse([w for w in api.writes if "/issues/8/" in w[1]])

    def test_event_pr_on_a_non_target_base_is_skipped_label_kept_no_comment(self):
        # PR 223 into `next`: the batch bot must not strip merge:ready, the next bot needs it.
        api = MultiApi({7: green(7)})
        api.prs[7]["base"] = {"ref": "next", "repo": {"full_name": REPO}}
        res = bot.run(api, {"workflow_run": {"head_sha": "sha7"}}, dict(CFG, target_branches=["batch/*", "rc/*"]), False)
        self.assertEqual(res[0]["decision"], "skip")
        self.assertFalse([w for w in api.writes if "/issues/7/" in w[1]])

    def test_event_pr_on_main_is_still_refused(self):
        api = MultiApi({7: green(7)})
        api.prs[7]["base"] = {"ref": "main", "repo": {"full_name": REPO}}
        res = bot.run(api, {"workflow_run": {"head_sha": "sha7"}}, CFG, False)
        self.assertEqual(res[0]["decision"], "refuse")

    def test_swept_in_pr_on_a_target_base_is_still_judged(self):
        api, res = self.go({"workflow_run": {"head_sha": "sha7"}}, base="batch/y")
        self.assertEqual({r["pr"]: r["decision"] for r in res}, {7: "merge", 8: "merge"})


class ApiBudget(unittest.TestCase):
    """GITHUB_TOKEN allows 1000 REST requests/hour/repo and every bot run sweeps: a swept-in PR that only waits must be
    cheap, one that failed must still be refused, and the event's own PR is always judged in full."""

    def waiting(self, **kw):
        return ([run_(8, prs=(8,), branch="feat8", status="in_progress", **kw)], [{"filename": "a"}])

    def test_waiting_swept_in_pr_costs_at_most_two_reads(self):
        api = MultiApi({7: green(7), 8: self.waiting()})
        pr8 = api.prs[8]
        pr8["_sweep_only"] = True
        before = len(api.gets)
        self.assertEqual(bot.evaluate(api, pr8, CFG)[0], "wait")
        reads = api.gets[before:]
        self.assertLessEqual(len(reads), 2, reads)
        self.assertTrue(reads[0].startswith(f"/repos/{REPO}/actions/runs?head_sha=sha8"), reads)
        self.assertFalse([g for g in reads if g.endswith("/jobs") or g.endswith("/files") or g == f"/repos/{REPO}"], reads)

    def test_swept_in_pr_with_no_run_yet_waits_cheaply(self):
        api = MultiApi({7: green(7), 8: ([], [{"filename": "a"}])})
        api.prs[8]["_sweep_only"] = True
        before = len(api.gets)
        self.assertEqual(bot.evaluate(api, api.prs[8], CFG)[0], "wait")
        self.assertLessEqual(len(api.gets) - before, 2)

    def test_event_pr_is_still_evaluated_fully(self):
        api = MultiApi({7: ([run_(7, prs=(7,), branch="feat7", status="in_progress")], [{"filename": "a"}]),
                        8: self.waiting()})
        prs = bot.find_prs(api, {"workflow_run": {"head_sha": "sha7"}})
        self.assertTrue(prs[0]["_event"] and not prs[0].get("_sweep_only"))
        self.assertTrue(prs[1]["_sweep_only"])
        api.gets.clear()
        for p in prs:
            bot.evaluate(api, p, CFG)
        self.assertTrue([g for g in api.gets if g.endswith("/jobs")], "the event PR reads its jobs")
        self.assertTrue([g for g in api.gets if "pulls/7/files" in g], "the event PR reads its files")
        self.assertFalse([g for g in api.gets if "pulls/8/files" in g or "actions/runs/8/jobs" in g], "the swept PR does not")

    def test_swept_in_pr_with_a_completed_failed_run_is_refused_even_beside_a_running_one(self):
        runs = [run_(8, prs=(8,), branch="feat8", conclusion="failure"),
                run_(9, prs=(8,), branch="feat8", status="in_progress", wf=2, name="other")]
        api = MultiApi({7: green(7), 8: (runs, [{"filename": "a"}])})
        res = bot.run(api, {"workflow_run": {"head_sha": "sha7"}}, CFG, False)
        self.assertEqual({r["pr"]: r["decision"] for r in res}, {7: "merge", 8: "refuse"})
        self.assertEqual([w[0] for w in api.writes if "/issues/8/" in w[1]], ["DELETE", "POST"])

    def test_cheap_path_never_merges(self):
        # a swept-in PR whose runs are all green is judged in full (and may merge); the cheap path only returns wait
        api = MultiApi({7: green(7), 8: green(8)})
        res = bot.run(api, {"workflow_run": {"head_sha": "sha7"}}, CFG, False)
        self.assertEqual({r["pr"]: r["decision"] for r in res}, {7: "merge", 8: "merge"})
        api = MultiApi({7: green(7), 8: self.waiting()})
        res = bot.run(api, {"workflow_run": {"head_sha": "sha7"}}, CFG, False)
        self.assertFalse([w for w in api.writes if "/pulls/8/" in w[1] or "/issues/8/" in w[1]])

    def test_cheap_path_does_not_merge_when_all_runs_are_green_but_the_pr_is_unmergeable(self):
        # run-level conclusion "success" on every completed run: the cheap path must not return merge by itself; the
        # full path still refuses a draft and a protected path
        def swept(**kw):
            specs = {7: green(7), 8: green(8, run_conclusion="success")}
            if "files" in kw:
                specs[8] = (specs[8][0], kw.pop("files"))
            api = MultiApi(specs)
            api.prs[8].update(kw)
            api.prs[8]["_sweep_only"] = True
            return api
        for label, kw in (("draft", {"draft": True}), ("protected path", {"files": [{"filename": "toolkit/x.py"}]})):
            api = swept(**kw)
            self.assertEqual(bot.evaluate(api, api.prs[8], CFG)[0], "refuse", label)
        api = swept()
        self.assertEqual(bot.evaluate(api, api.prs[8], CFG)[0], "merge")   # control: otherwise mergeable

    def test_runs_read_is_reused_by_the_full_evaluation(self):
        api = MultiApi({7: green(7), 8: green(8)})
        bot.run(api, {"workflow_run": {"head_sha": "sha7"}}, CFG, True)
        self.assertEqual(len([g for g in api.gets if "head_sha=sha8" in g]), 1)

    def test_repo_is_read_once_per_run(self):
        api = MultiApi({7: green(7), 8: green(8), 9: green(9)})
        bot.run(api, {"workflow_run": {"head_sha": "sha7"}}, CFG, True)
        self.assertEqual(api.gets.count(f"/repos/{REPO}"), 1)

    def test_caps_event_runs_ten_and_sweeps_twenty_five(self):
        self.assertEqual((bot.EVENT_MAX_PRS, bot.MAX_PRS), (10, 25))
        specs = {n: green(n) for n in range(1, 41)}
        err = io.StringIO()
        with redirect_stderr(err):
            ev = bot.find_prs(MultiApi(specs), {"workflow_run": {"head_sha": "sha40"}})
            sw = bot.find_prs(MultiApi(specs), {"schedule": "x"})
            dp = bot.find_prs(MultiApi(specs), {"inputs": {}})
        self.assertEqual(len(ev), 10)
        self.assertEqual(ev[0]["number"], 40)   # the event's own PR is always kept
        self.assertEqual(len(sw), 25)
        self.assertEqual(len(dp), 25)
        self.assertIn("::warning::", err.getvalue())


class EventErrors(unittest.TestCase):
    def main(self, event, broken):
        api = MultiApi({7: green(7), 8: green(8)})
        real = api.get
        def get(path):
            return real(path)
        api.get = get
        realp = api.paged
        def paged(path, key=None):   # the failure happens while EVALUATING the PR (not while reading it)
            if f"head_sha=sha{broken}" in path:
                raise RuntimeError("runs boom")
            return realp(path, key)
        api.paged = paged
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(event, f)
        env = {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": REPO}
        with mock.patch.dict(os.environ, env), mock.patch.object(bot, "Api", lambda *a, **k: api), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return bot.main(["--event-path", f.name, "--required-checks", "build", "--target-branches", "batch/*",
                             "--dry-run"])

    def test_dispatch_with_pr_fails_when_that_pr_errors_even_if_a_swept_pr_succeeds(self):
        self.assertEqual(self.main({"inputs": {"pr": "7"}}, 7), 1)
        self.assertEqual(self.main({"inputs": {"pr": "7"}}, 8), 0)   # only the swept-in PR broke
        self.assertEqual(self.main({"inputs": {}}, 8), 0)            # pure sweep: one of two broke
        self.assertEqual(self.main({"pull_request": {"number": 7}}, 7), 1)

    def test_event_pr_error_inside_the_run_is_flagged_event_not_sweep_only(self):
        api = MultiApi({7: green(7), 8: green(8)})
        res = bot.run(api, {"inputs": {"pr": "7"}}, CFG, True)
        self.assertNotIn("sweep_only", [r for r in res if r["pr"] == 7][0])
        self.assertTrue([r for r in res if r["pr"] == 8][0]["sweep_only"])

    def test_event_run_with_no_matching_pr_is_a_skip_when_listing_fails(self):
        api = MultiApi({7: green(7)})
        real = api.paged
        def paged(path, key=None):
            if "/issues?" in path:
                raise bot.ApiError(500, "x")
            return real(path, key)
        api.paged = paged
        err = io.StringIO()
        with redirect_stderr(err):
            res = bot.run(api, {"workflow_run": {"head_sha": "nomatch"}}, CFG, True)   # e.g. a push run on main
        self.assertEqual([(r["pr"], r["decision"]) for r in res], [(None, "skip")])
        self.assertIn("could not list", err.getvalue())
        with self.assertRaises(bot.ApiError):
            bot.run(api, {"schedule": "x"}, CFG, True)

    def test_refusal_comment_failure_after_label_removal_warns_naming_the_pr(self):
        api = FakeApi()
        real = api.request
        def request(method, path, body=None):
            if method == "POST":
                raise bot.ApiError(403, "no")
            return real(method, path, body)
        api.request = request
        err = io.StringIO()
        with redirect_stderr(err), self.assertRaises(bot.ApiError):
            bot.refuse(api, make_pr(), ["required check `build` concluded `failure`"])
        self.assertIn("::warning::PR 7", err.getvalue())
        self.assertIn("concluded", err.getvalue())
        self.assertEqual([w[0] for w in api.writes], ["DELETE"])


class WorkflowPermissions(unittest.TestCase):
    """close_linked_issues writes to the issues API (comment + PATCH state), which needs `issues: write` on the job and
    on every caller (their top level is `permissions: {}`). A missing right is a 403 the bot only logs as a warning."""
    ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
    FILES = (".github/workflows/merge-bot.yml", "examples/merge-bot/merge-bot-caller.yml")

    def job_permissions(self, rel):
        with open(os.path.join(self.ROOT, rel), encoding="utf-8") as f:
            lines = f.read().splitlines()
        start = next(i for i, l in enumerate(lines) if re.match(r"^    permissions:\s*$", l))   # job level, 4 spaces
        rights = {}
        for l in lines[start + 1:]:
            m = re.match(r"^      ([a-z-]+):\s*(\w+)", l)
            if not m:
                break
            rights[m.group(1)] = m.group(2)
        return rights

    def test_code_calls_the_issues_api_with_writes(self):
        src = inspect.getsource(bot.close_linked_issues)
        self.assertIn('"POST", f"/repos/{api.repo}/issues/{issue}/comments"', src)
        self.assertIn('"PATCH", f"/repos/{api.repo}/issues/{issue}"', src)

    def test_job_and_callers_grant_issues_write(self):
        for rel in self.FILES:
            rights = self.job_permissions(rel)
            self.assertEqual(rights.get("issues"), "write", f"{rel}: {rights}")
            for need in ("contents", "pull-requests", "actions"):
                self.assertEqual(rights.get(need), "write", f"{rel}: {need}")


SHA = "a" * 40
BOT = {"login": "github-actions[bot]", "type": "Bot"}
PROT = [{"filename": "toolkit/x.py"}, {"filename": ".github/workflows/a.yml"}]


def sync_pr(user=BOT, head_ref="main", head_repo=REPO, base="batch/x", base_repo=REPO, sha=SHA, **kw):
    return make_pr(user=user, base={"ref": base, "repo": {"full_name": base_repo}},
                   head={"sha": sha, "ref": head_ref, "repo": {"full_name": head_repo}}, **kw)


class PureSync(unittest.TestCase):
    """A main -> batch sync PR by the Actions bot may touch protected paths; nothing else may."""
    EVENT = {"pull_request": {"number": 7}}

    def api(self, files=PROT, runs=None, **kw):
        return FakeApi(pr=sync_pr(**kw), files=files, runs=runs)

    def assert_refused(self, api, cfg=CFG):
        d, r = decide(api, cfg)
        self.assertEqual(d, "refuse")
        self.assertTrue(any("decide how PRs are judged" in x for x in r), r)
        res = bot.run(api, self.EVENT, cfg, False)
        self.assertEqual(res[0]["decision"], "refuse")
        self.assertFalse([w for w in api.writes if w[0] == "PUT"], "must not merge")

    def test_positive_merges_with_merge_commit(self):
        api = self.api()
        self.assertEqual(decide(api), ("merge", []))
        api = self.api()
        res = bot.run(api, self.EVENT, CFG, False)
        self.assertEqual(res[0]["decision"], "merge")
        self.assertEqual(api.writes[0], ("PUT", f"/repos/{REPO}/pulls/7/merge", {"merge_method": "merge", "sha": SHA}))

    def test_positive_identical_status(self):
        api = self.api()
        api.compare = {"status": "identical", "ahead_by": 0}
        self.assertEqual(decide(api)[0], "merge")

    def test_merge_method_is_merge_even_with_squash_rule_and_no_rules(self):
        for rules in ([], [{"base": "batch/*", "head": "main", "method": "squash"}]):
            api = self.api()
            bot.run(api, self.EVENT, dict(CFG, merge_methods=rules), False)
            self.assertEqual(api.writes[0][2]["merge_method"], "merge", rules)

    def test_ordinary_pr_keeps_squash(self):
        api = FakeApi()
        bot.run(api, self.EVENT, CFG, False)
        self.assertEqual(api.writes[0][2]["merge_method"], "squash")

    def test_other_rules_unchanged_failed_check(self):
        d, _ = decide(self.api(runs=[run_(1, conclusion="failure", branch="main")]))
        self.assertEqual(d, "refuse")

    def test_other_rules_unchanged_conflict_draft_label(self):
        self.assertEqual(decide(self.api(mergeable=False))[0], "refuse")
        self.assertEqual(decide(self.api(draft=True))[0], "refuse")
        self.assertEqual(decide(self.api(labels=[]))[0], "skip")

    def test_sync_touching_no_protected_path_still_merges_with_merge_commit(self):
        for files in ([{"filename": "a.md"}], []):
            api = self.api(files=files)
            res = bot.run(api, self.EVENT, CFG, False)
            self.assertEqual(res[0]["decision"], "merge")
            self.assertEqual(api.writes[0],
                             ("PUT", f"/repos/{REPO}/pulls/7/merge", {"merge_method": "merge", "sha": SHA}))

    def test_sync_without_protected_files_unchanged(self):
        self.assertEqual(decide(self.api(files=[{"filename": "a.md"}]))[0], "merge")

    def test_abuse_fork_pr_with_main_head(self):
        d, r = decide(self.api(head_repo="evil/r"))
        self.assertEqual(d, "skip")
        api = self.api(head_repo="evil/r")
        bot.run(api, self.EVENT, CFG, False)
        self.assertEqual(api.writes, [])

    def test_abuse_base_repo_other(self):
        self.assertEqual(decide(self.api(base_repo="evil/r"))[0], "skip")

    def test_abuse_human_author_with_head_main(self):
        self.assert_refused(self.api(user={"login": "mallory", "type": "User"}))

    def test_abuse_bot_login_but_user_type(self):
        self.assert_refused(self.api(user={"login": "github-actions[bot]", "type": "User"}))

    def test_abuse_bot_type_but_other_login(self):
        self.assert_refused(self.api(user={"login": "dependabot[bot]", "type": "Bot"}))
        self.assert_refused(self.api(user={"login": "github-actions", "type": "Bot"}))

    def test_abuse_missing_user(self):
        self.assert_refused(self.api(user=None))

    def test_abuse_bot_authored_other_branch(self):
        self.assert_refused(self.api(head_ref="claude/feat-1-x"))
        self.assert_refused(self.api(head_ref="release"))
        self.assert_refused(self.api(head_ref="main2"))

    def test_abuse_head_ahead_of_main(self):
        api = self.api()
        api.compare = {"status": "ahead", "ahead_by": 1, "behind_by": 0}
        self.assert_refused(api)

    def test_abuse_head_diverged(self):
        api = self.api()
        api.compare = {"status": "diverged", "ahead_by": 2, "behind_by": 5}
        self.assert_refused(api)

    def test_abuse_behind_but_ahead_by_nonzero(self):
        api = self.api()
        api.compare = {"status": "behind", "ahead_by": 1}
        self.assert_refused(api)
        api.compare = {"status": "identical"}   # ahead_by missing
        self.assert_refused(api)

    def test_abuse_compare_not_a_known_status(self):
        api = self.api()
        api.compare = {}
        self.assert_refused(api)

    def test_abuse_short_or_odd_sha_never_reaches_compare(self):
        for sha in ("abc", "main", "../x", SHA.upper(), SHA + "0"):
            api = self.api(sha=sha)
            api.compare = {"status": "identical", "ahead_by": 0}
            self.assert_refused(api)
            self.assertFalse([g for g in api.gets if "/compare/" in g], sha)

    def test_abuse_base_is_default_branch(self):
        cfg = dict(CFG, target_branches=["*"])
        d, r = decide(self.api(base="main"), cfg)
        self.assertEqual(d, "refuse")
        self.assertIn("never merged", r[0])

    def test_abuse_base_not_in_targets(self):
        d, r = decide(self.api(base="feature/x"))
        self.assertEqual(d, "skip")   # never merged, and left alone for the bot that owns that base
        self.assertTrue(any("target_branches" in x for x in r))

    def test_abuse_custom_default_branch_name(self):
        api = FakeApi(pr=sync_pr(head_ref="main"), files=PROT, default="trunk")
        self.assert_refused(api)

    def test_sync_with_custom_default_branch(self):
        api = FakeApi(pr=sync_pr(head_ref="trunk"), files=PROT, default="trunk")
        self.assertEqual(decide(api)[0], "merge")
        self.assertIn(f"/repos/{REPO}/compare/trunk...{SHA}", api.gets)

    def test_compare_uses_main_as_base_and_head_sha(self):
        api = self.api()
        decide(api)
        self.assertIn(f"/repos/{REPO}/compare/main...{SHA}", api.gets)

    def test_toctou_head_moved_before_merge(self):
        api = self.api()
        api.fresh = sync_pr(sha="b" * 40)
        res = bot.run(api, self.EVENT, CFG, False)
        self.assertEqual(res[0]["decision"], "refuse")
        self.assertFalse([w for w in api.writes if w[0] == "PUT"])

    def test_toctou_no_longer_ancestor_at_merge(self):
        api = self.api()
        orig_get = api.get
        calls = []

        def get(path):
            if "/compare/" in path:
                calls.append(path)
                if len(calls) > 1:   # evaluate saw an ancestor; main rewound / head not an ancestor by merge time
                    return {"status": "diverged", "ahead_by": 1}
            return orig_get(path)
        api.get = get
        res = bot.run(api, self.EVENT, CFG, False)
        self.assertEqual(len(calls), 2)
        self.assertEqual(res[0]["decision"], "refuse")
        self.assertFalse([w for w in api.writes if w[0] == "PUT"])
        self.assertIn("pure main", next(w for w in api.writes if w[0] == "POST")[2]["body"])

    def test_toctou_author_or_head_ref_changed_at_merge(self):
        for fresh in (sync_pr(user={"login": "mallory", "type": "User"}), sync_pr(head_ref="feat")):
            api = self.api()
            api.fresh = fresh
            res = bot.run(api, self.EVENT, CFG, False)
            self.assertEqual(res[0]["decision"], "refuse")
            self.assertFalse([w for w in api.writes if w[0] == "PUT"])

    def test_put_carries_evaluated_sha(self):
        api = self.api()
        bot.run(api, self.EVENT, CFG, False)
        self.assertEqual(api.writes[0][2]["sha"], SHA)

    def test_sync_closes_no_issues(self):
        api = self.api()
        api.pr["body"] = "Closes #5"
        bot.run(api, self.EVENT, CFG, False)
        self.assertEqual([w for w in api.writes if w[0] == "PATCH"], [])


class PureSyncDirect(unittest.TestCase):
    """pure_sync is also called on the fresh PR at merge time, so each guard is pinned on its own."""

    def ok(self, **kw):
        return bot.pure_sync(FakeApi(pr=sync_pr(**kw)), sync_pr(**kw), CFG)[0]

    def test_positive(self):
        self.assertTrue(self.ok())

    def test_fork_head_repo(self):
        self.assertFalse(self.ok(head_repo="evil/r"))
        self.assertFalse(self.ok(head_repo=None))

    def test_other_base_repo(self):
        self.assertFalse(self.ok(base_repo="evil/r"))

    def test_status_must_be_identical_or_behind(self):
        for status in ("ahead", "diverged", None):
            api = FakeApi(pr=sync_pr())
            api.compare = {"status": status, "ahead_by": 0}
            self.assertFalse(bot.pure_sync(api, sync_pr(), CFG)[0], status)


if __name__ == "__main__":
    unittest.main()
