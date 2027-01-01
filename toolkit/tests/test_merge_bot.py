"""Tests for botvaerk_merge_bot. Run: python3 -m unittest discover -s toolkit/tests -t toolkit"""
import inspect
import io
import json
import os
import re
import unittest
import tempfile
from datetime import timedelta
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

import botvaerk_merge_bot as bot
from botvaerk_forge import ForgeError, GitHubForge
from botvaerk_forge.fake import FakeForge
from botvaerk_checks.lib.codeowners import LOCATIONS

REPO = "o/r"
CFG = {"target_branches": ["batch/*"], "required_checks": ["build"], "post_merge_workflow": "post.yml",
       "sleep": lambda s: None}


def run_(i, name="build", conclusion="success", status="completed", wf=1, number=None, event="pull_request",
         prs=(7,), branch="feat", repo=REPO, actor=None, run_conclusion=None):
    """A workflow run with one job `name`, in scope for PR 7 by default; returns (run, job). run_conclusion sets the
    run-level conclusion (absent by default, as the job's `conclusion` is what most tests exercise)."""
    run = {"id": i, "workflow_id": wf, "run_number": number or i, "created_at": f"2026-01-01T00:00:{i:02d}Z",
           "status": status, "event": event, "pull_requests": [{"number": n} for n in prs], "head_branch": branch,
           "head_repository": {"full_name": repo}, "head_sha": "abc"}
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


def on_head(runs, sha):
    """Put run_()'s default-sha runs on the PR head `sha`; a test's own head_sha stays."""
    for r in runs:
        if r.get("head_sha") == "abc":
            r["head_sha"] = sha
    return runs


class Fake(FakeForge):
    """FakeForge for one PR 7 (the event's own PR) with the given runs (list of (run, job)), files and default branch.
    The first get_pr(7) returns `pr`; later reads (the pre-merge re-fetch) return `fresh` when a test sets it."""

    def __init__(self, runs=None, files=None, default="main", pr=None):
        pairs = [run_(1)] if runs is None else runs
        self.pr = pr or make_pr()
        super().__init__(
            prs={7: self.pr}, files={7: files or [{"filename": "src/a.py"}]}, default=default, repo=REPO,
            jobs={r["id"]: [j for r2, j in pairs if r2["id"] == r["id"]] for r, _ in pairs},
            runs={self.pr["head"]["sha"]: on_head([r for r, _ in pairs], self.pr["head"]["sha"])})
        self.fresh, self.pr_gets = None, 0
        self.cmp = {"status": "behind", "ahead_by": 0, "behind_by": 3}
        self.labelled = [{"number": 7, "pull_request": {}}]

    @property
    def labelled(self):
        return list(self.issues.values())

    @labelled.setter
    def labelled(self, items):
        """The open issues/PRs carrying merge:ready, as list_issues sees them."""
        self.issues = {i["number"]: dict(i, state="open", labels=[{"name": "merge:ready"}]) for i in items}

    def compare(self, base, head):
        self.reads.append(("compare", base, head))
        return self.cmp

    def get_pr(self, number):
        if number != 7:
            return super().get_pr(number)
        self.reads.append(("get_pr", 7))
        self.pr_gets += 1
        return self.fresh if self.fresh is not None and self.pr_gets > 1 else self.pr


def refuse_write(forge, name, err, when=lambda *a: True):
    """Make forge.<name> fail with `err` after it recorded the write (when `when(*args)` holds)."""
    real = getattr(forge, name)

    def boom(*a, **k):
        result = real(*a, **k)
        if when(*a):
            raise err
        return result
    setattr(forge, name, boom)


def fail_read(forge, name, err, when=lambda *a: True):
    """Make forge.<name> raise `err` instead of answering (when `when(*args)` holds)."""
    real = getattr(forge, name)

    def boom(*a, **k):
        if when(*a):
            raise err
        return real(*a, **k)
    setattr(forge, name, boom)


def decide(forge=None, cfg=None, pr=None):
    forge = forge or Fake()
    return bot.evaluate(forge, pr or forge.pr, cfg or CFG)


orig = bot.find_prs


def at(second):
    return f"2026-01-01T00:00:{second:02d}Z"


def labelled_at(second, name="merge:ready", event="labeled"):
    return {"event": event, "label": {"name": name}, "created_at": at(second)}


class StaleRedRun(unittest.TestCase):
    """#192: the label starts a new gate run that may not be listed yet when the bot reads the old red one."""

    def judge(self, later=(), label=10, age=5, first=1, events=None):
        """Run `first` (second of the day it was created) is red; `later` are listed only after the bot slept."""
        old = run_(first, conclusion="failure")
        forge = Fake(runs=[old, *later])
        head = forge.pr["head"]["sha"]
        listed = list(forge.runs[head])
        forge.runs[head] = listed[:1]
        forge.events[7] = [labelled_at(label)] if events is None else events
        self.slept = []

        def sleep(seconds):
            self.slept.append(seconds)
            forge.runs[head] = listed
        now = bot.parse_time(at(label)) + timedelta(seconds=age)
        return decide(forge, dict(CFG, sleep=sleep, now=lambda: now))[0]

    def test_a_new_green_run_replaces_the_old_red_one(self):
        self.assertEqual(self.judge([run_(11)]), "merge")
        self.assertEqual(self.slept, [55])

    def test_a_new_run_still_going_is_a_wait(self):
        self.assertEqual(self.judge([run_(11, status="queued")]), "wait")

    def test_a_new_red_run_is_refused(self):
        self.assertEqual(self.judge([run_(11, conclusion="failure")]), "refuse")

    def test_no_new_run_is_refused_after_one_wait(self):
        self.assertEqual(self.judge(), "refuse")
        self.assertEqual(self.slept, [55])

    def test_an_old_label_is_refused_at_once(self):
        self.assertEqual(self.judge([run_(11)], age=bot.SETTLE_SECONDS), "refuse")
        self.assertEqual(self.slept, [])

    def test_a_red_run_started_after_the_label_is_refused_at_once(self):
        self.assertEqual(self.judge(first=12), "refuse")
        self.assertEqual(self.slept, [])

    def test_only_the_merge_label_counts(self):
        for events in ([], [labelled_at(10, "qa:done")], [labelled_at(10, event="unlabeled")]):
            self.assertEqual(self.judge([run_(11)], events=events), "refuse", events)
            self.assertEqual(self.slept, [])

    def test_the_wait_is_never_longer_than_the_settle_time(self):  # clock skew
        self.judge(age=-10, label=20)
        self.assertEqual(self.slept, [bot.SETTLE_SECONDS])

    def test_unreadable_events_are_refused(self):
        forge = Fake(runs=[run_(1, conclusion="failure")])
        fail_read(forge, "issue_events", ForgeError(403, "no"))
        self.assertEqual(decide(forge)[0], "refuse")


class SkippedDraftGate(unittest.TestCase):
    """#512: a draft marked ready and labelled at once; only the draft's skipped `gate` run may be listed yet."""
    CFG = dict(CFG, required_checks=["build", "gate / merge-gate"])

    def judge(self, later=(), age=5, first=2):
        listed = [run_(1), run_(first, "gate", "skipped", wf=2, run_conclusion="skipped")]
        forge = Fake(runs=[*listed, *later])
        head = forge.pr["head"]["sha"]
        every = list(forge.runs[head])
        forge.runs[head] = every[:2]
        forge.events[7] = [labelled_at(10)]
        self.slept = []

        def sleep(seconds):
            self.slept.append(seconds)
            forge.runs[head] = every
        now = bot.parse_time(at(10)) + timedelta(seconds=age)
        return decide(forge, dict(self.CFG, sleep=sleep, now=lambda: now))[0]

    def test_inside_the_window_it_waits_for_the_new_run(self):
        for first in (2, 12):   # the skipped run started before the label, or the label on the draft started it
            self.assertEqual(self.judge([run_(20, "gate / merge-gate", status="queued", wf=2)], first=first), "wait")
            self.assertEqual(self.slept, [55])

    def test_after_the_window_it_refuses_at_once(self):
        self.assertEqual(self.judge(age=bot.SETTLE_SECONDS), "refuse")
        self.assertEqual(self.slept, [])

    def test_it_is_never_green(self):
        self.assertEqual(self.judge(), "refuse")   # still only the skipped run after the wait
        self.assertEqual(self.slept, [55])


class Refusals(unittest.TestCase):
    def test_happy_path(self):
        self.assertEqual(decide(), ("merge", []))

    def test_base_not_matching_targets(self):
        pr = make_pr(base={"ref": "feature/x", "repo": {"full_name": REPO}})
        d, r = decide(Fake(pr=pr))
        self.assertEqual(d, "skip")   # belongs to another bot: left alone, no comment, label kept
        self.assertIn("target_branches", r[0])

    def test_hard_block_main_release_default_even_with_star(self):
        cfg = dict(CFG, target_branches=["*"])
        for base in ("main", "release", "trunk"):
            pr = make_pr(base={"ref": base, "repo": {"full_name": REPO}})
            d, r = decide(Fake(pr=pr, default="trunk"), cfg)
            self.assertEqual(d, "refuse", base)
            self.assertIn("never merged", r[0])

    def test_allow_trunk_accepts_main_but_never_release_nor_by_default(self):
        cfg = dict(CFG, target_branches=["main", "release"], allow_trunk=True)
        d, _ = decide(Fake(pr=make_pr(base={"ref": "main", "repo": {"full_name": REPO}}), default="main"), cfg)
        self.assertEqual(d, "merge")
        d, r = decide(Fake(pr=make_pr(base={"ref": "release", "repo": {"full_name": REPO}}), default="main"), cfg)
        self.assertEqual(d, "refuse")
        self.assertIn("never merged", r[0])
        d, _ = decide(Fake(pr=make_pr(base={"ref": "main", "repo": {"full_name": REPO}}), default="main"),
                      dict(cfg, allow_trunk=False))
        self.assertEqual(d, "refuse")

    def test_missing_check(self):
        d, r = decide(Fake(runs=[]))
        self.assertEqual(d, "wait")
        self.assertIn("not present", r[0])
        d, r = decide(Fake(runs=[run_(1, name="other", status="in_progress")]))
        self.assertEqual(d, "wait")

    def test_name_never_reported_by_completed_runs_refuses(self):
        d, r = decide(Fake(runs=[run_(1, name="other")]))
        self.assertEqual(d, "refuse")
        self.assertIn("never reported", r[0])
        self.assertIn("typos", r[0])

    def test_failed_check(self):
        d, _ = decide(Fake(runs=[run_(1, conclusion="failure")]))
        self.assertEqual(d, "refuse")

    def test_empty_required_checks(self):
        d, _ = decide(cfg=dict(CFG, required_checks=[]))
        self.assertEqual(d, "refuse")

    def test_substring_name_does_not_count(self):
        d, _ = decide(Fake(runs=[run_(1, name="build (linux)")]))
        self.assertEqual(d, "refuse")

    def test_protected_paths(self):
        for f in (".github/workflows/a.yml", ".github/actions/x/action.yml", ".github/CODEOWNERS",
                  ".botvaerk/config.json", "toolkit/x.py"):
            d, r = decide(Fake(files=[{"filename": "ok.md"}, {"filename": f}]))
            self.assertEqual(d, "refuse", f)
            self.assertIn(f, r[0])

    def test_codeowners_of_every_location_protected(self):
        for f in LOCATIONS:
            self.assertEqual(decide(Fake(files=[{"filename": f}]))[0], "refuse", f)

    def test_extra_protected_paths_from_input(self):
        cfg = dict(CFG, protected_paths=["scripts/check_fragments.py", "/ops/"])
        for f in ("scripts/check_fragments.py", "ops/x.yml"):
            d, r = decide(Fake(files=[{"filename": f}]), cfg)
            self.assertEqual(d, "refuse", f)
            self.assertIn(f, r[0])
        self.assertEqual(decide(Fake(files=[{"filename": "scripts/other.py"}]), cfg)[0], "merge")
        self.assertEqual(decide(Fake(files=[{"filename": "scripts/check_fragments.py"}]))[0], "merge")

    def test_protected_paths_env_and_flag(self):
        import os, tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"pull_request": {"number": 7}}, f)
        self.addCleanup(os.unlink, f.name)
        seen = []
        env = {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": REPO, "INPUT_PROTECTED_PATHS": "a/b,\nc/"}
        with mock.patch.dict(os.environ, env), mock.patch.object(bot, "run", lambda forge, e, cfg, d: seen.append(cfg) or []):
            bot.main(["--event-path", f.name])
            bot.main(["--event-path", f.name, "--protected-paths", "x/y"])
        self.assertEqual([c["protected_paths"] for c in seen], [["a/b", "c/"], ["x/y"]])

    def test_protected_path_by_rename(self):
        d, _ = decide(Fake(files=[{"filename": "x.yml", "previous_filename": ".github/workflows/a.yml"}]))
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
                "body": f"### QA report\nQA by: qa thread | {model}\n{rev}Overall: {verdict}\n| AC1 | PASS | 3 passed |\n{extra}"}

    def go(self, labels=("merge:ready",), comments=None, extra=("env-only",), on=True,
           built="Built by: dev | Sonnet 5.5", runs=None, body=None, issues=None, ref="feat"):
        pr = make_pr(labels=[{"name": n} for n in labels], body=built if body is None else body,
                     head={"sha": self.HEAD, "ref": ref, "repo": {"full_name": REPO}})
        forge = Fake(runs=runs or [run_(1), run_(2, name="env-only", wf=2)], files=self.PATH, pr=pr)
        forge.comments = {7: [self.qa()] if comments is None else comments}
        forge.issues = issues or {}
        forge.texts = {(".botvaerk/config.json", "batch/x"): LandProtectedEnvOnly.CONFIG,
                       (".github/workflows/a.yml", self.HEAD): "on: push\njobs:\n  a:\n    runs-on: x\n"}
        cfg = dict(CFG, land_protected=on, protected_required_checks=list(extra))
        return bot.evaluate(forge, pr, cfg)

    def test_default_off_unchanged(self):
        d, r = self.go(on=False)
        self.assertEqual(d, "refuse")
        self.assertIn("decide how PRs are judged", r[0])
        forge = Fake(files=self.PATH)   # key absent entirely
        self.assertEqual(bot.evaluate(forge, forge.pr, CFG)[0], "refuse")

    def test_on_all_conditions_lands(self):
        self.assertEqual(self.go(), ("merge", []))

    def test_test_plan_of_the_linked_issue_needs_a_row_per_criterion(self):
        issues = {9: {"body": "## Test plan\nAC1: unit\nAC2: e2e\n"}}
        d, r = self.go(issues=issues, ref="claude/fix-9-x")
        self.assertEqual(d, "refuse")
        self.assertIn("AC2", " ".join(r))
        self.assertEqual(self.go(issues={9: {"body": "## Test plan\nAC1: unit\n"}}, ref="claude/fix-9-x")[0], "merge")

    def test_an_unreadable_linked_issue_refuses(self):
        d, r = self.go(issues={}, ref="claude/fix-9-x")   # the fake answers 404
        self.assertEqual(d, "refuse")
        self.assertIn("cannot read the linked issue", " ".join(r))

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
        forge = Fake(files=self.PATH, pr=pr)
        self.assertEqual(bot.evaluate(forge, pr, dict(CFG, land_protected=True))[0], "skip")
        forge = Fake(files=[{"filename": "src/a.py"}])
        self.assertEqual(bot.evaluate(forge, forge.pr, dict(CFG, land_protected=True))[0], "merge")

    def test_input_plumbing(self):
        from botvaerk_next import common
        cfg = common.load_cfg({"INPUT_BASE": "main", "INPUT_TRUNK": "true", "INPUT_LAND_PROTECTED": "true", "INPUT_PROTECTED_REQUIRED_CHECKS": "a, b"})
        self.assertEqual((cfg["land_protected"], cfg["protected_required_checks"]), (True, ["a", "b"]))
        self.assertFalse(common.load_cfg({"INPUT_BASE": "main", "INPUT_TRUNK": "true"})["land_protected"])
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



class LandProtectedEnvOnly(unittest.TestCase):
    """The bot runs build.merge-bot-env-only itself before a protected landing: a green CI job of the PR is not enough."""
    PATH = ".github/workflows/a.yml"
    CONFIG = json.dumps({"params": {"build.merge-bot-env-only": {"allowed_files": []}}})
    GOOD = "on: push\njobs:\n  a:\n    runs-on: x\n"
    BAD = GOOD + "    environment: merge-bot\n"

    def go(self, head=None, config=CONFIG, base_text=None, files=None, forge_error=None, on_main=None):
        inner = LandProtected()
        files = [{"filename": self.PATH}] if files is None else files
        texts = {(".botvaerk/config.json", "batch/x"): config, (self.PATH, inner.HEAD): head,
                 (self.PATH, "batch/x"): base_text}
        real = Fake.file_text

        def file_text(forge, path, ref):
            if forge_error:
                raise forge_error
            forge.texts = {k: v for k, v in texts.items() if v is not None}
            return real(forge, path, ref)
        def reachable_from(forge, repo, branch, sha):
            return on_main if (repo, branch) == ("duroflex/botvaerk", "main") and sha in ("1" * 40, "2" * 40) else None
        with mock.patch.object(Fake, "file_text", file_text), mock.patch.object(Fake, "reachable_from", reachable_from), mock.patch.object(inner, "PATH", files):
            return inner.go()   # QA PASS and the CI job `env-only` green

    def test_clean_workflow_lands(self):
        self.assertEqual(self.go(head=self.GOOD), ("merge", []))

    def test_environment_user_is_refused_despite_green_job(self):
        d, r = self.go(head=self.BAD)
        self.assertEqual(d, "refuse")
        self.assertIn(f"build.merge-bot-env-only: `{self.PATH} job a: environment is merge-bot", r[0])

    def test_foreign_reusable_is_refused(self):
        d, r = self.go(head="on: push\njobs:\n  a:\n    uses: x/y/.github/workflows/z.yml@main\n")
        self.assertEqual(d, "refuse")
        self.assertIn("allowed_reusables", r[0])

    def test_an_older_toolkit_pin_is_refused(self):
        config = json.dumps({"params": {"build.merge-bot-env-only": {"allowed_files": []}}})
        head = ("on: push\njobs:\n  a:\n    runs-on: x\n    steps:\n      - uses: actions/checkout@v4\n        with:\n"
                "          repository: duroflex/botvaerk\n          ref: {}\n")
        d, r = self.go(head=head.format("2" * 40), base_text=head.format("3" * 40), config=config, on_main=True)
        self.assertEqual(d, "refuse")
        self.assertIn("a toolkit pin only moves forward", r[0])
        # the base re-pinned after the branch started: the PR's own diff changes no pin
        patch = f"@@ -9 +9,2 @@\n           ref: {'2' * 40}\n+# c"
        files = [{"filename": self.PATH, "status": "modified", "patch": patch}]
        self.assertEqual(self.go(head=head.format("2" * 40) + "# c\n", base_text=head.format("3" * 40), config=config,
                                 files=files), ("merge", []))

    def test_toolkit_path_entry_needs_a_commit_on_main(self):
        path = "duroflex/botvaerk/.github/workflows/reusable-wake-merge-bot.yml"
        config = json.dumps({"params": {"build.merge-bot-env-only": {"allowed_files": [], "allowed_reusables": [path]}}})
        head = f"on: push\njobs:\n  a:\n    uses: {path}@{'1' * 40}\n"
        self.assertEqual(self.go(head=head, config=config, on_main=True), ("merge", []))
        for on_main in (False, None):
            d, r = self.go(head=head, config=config, on_main=on_main)
            self.assertEqual(d, "refuse")
            self.assertIn("not confirmed to be on main", r[0])

    def test_unchanged_job_is_judged_against_the_base(self):
        self.assertEqual(self.go(head=self.BAD, base_text=self.BAD)[0], "merge")

    def test_finding_text_is_neutralised(self):
        d, r = self.go(head=self.GOOD + "    environment: ${{ '@someone`' }}\n")
        self.assertEqual(d, "refuse")
        self.assertNotIn("@", r[0])
        self.assertEqual(r[0].count("`"), 2)

    def test_fails_closed(self):
        for kw, why in ((dict(head=None), "cannot be read"), (dict(head="not yaml"), "cannot be parsed"),
                        (dict(head=self.GOOD, config='{"params": []}'), "could not run"),
                        (dict(head=self.GOOD, files=[{"filename": self.PATH}] + [{"filename": f"s/{i}"} for i in range(2999)]),
                         "3000 files or more"),
                        # no workflow among the listed files: the check SKIPs, but one may be among the unlisted ones
                        (dict(head=self.GOOD, files=[{"filename": ".github/CODEOWNERS"}] + [{"filename": f"s/{i}"} for i in range(2999)]),
                         "3000 files or more")):
            with self.subTest(why=why):
                d, r = self.go(**kw)
                self.assertEqual(d, "refuse")
                self.assertIn(why, " ".join(r))
        with self.assertRaises(ForgeError):
            self.go(head=self.GOOD, forge_error=ForgeError(500, "boom"))
        with self.assertRaises(ValueError):   # a config that is not JSON stops the bot before the check: no decision (#152)
            self.go(head=self.GOOD, config="{")

    def test_refused_without_allowed_files(self):
        null = json.dumps({"params": {"build.merge-bot-env-only": {"allowed_files": None}}})
        for config in (None, "{}", null):
            with self.subTest(config=config):
                d, r = self.go(head=self.GOOD, config=config)
                self.assertEqual(d, "refuse")
                text = " ".join(r)
                self.assertIn("not configured, and land_protected needs it", text)
                for part in (".botvaerk/config.json", "batch/x", '"build.merge-bot-env-only"', "allowed_files", "<job id>"):
                    self.assertIn(part, text)

    def test_the_refusal_shows_an_example_from_the_repos_bot_file(self):
        pin = "duroflex/botvaerk/.github/workflows/reusable-next-bot.yml@" + "a" * 40
        caller = f"on: push\njobs:\n  queue:\n    uses: {pin}\n  watch:\n    uses: {pin}\n  other:\n    runs-on: x\n"
        for path, env in ((".github/workflows/merge-bot.yml", {}),
                          (".github/workflows/my-bot.yml", {"GITHUB_WORKFLOW_REF": "o/r/.github/workflows/my-bot.yml@x"})):
            with self.subTest(path=path), mock.patch.dict(os.environ, env), mock.patch.object(
                    Fake, "file_text", lambda forge, p, ref: caller if p == path else None):
                forge = Fake()
                forge.repo = "o/r"
                example = json.loads(bot.env_only_example(forge, "main"))
                self.assertEqual(example["params"]["build.merge-bot-env-only"],
                                 {"allowed_files": [{"file": path, "jobs": ["queue", "watch"]}], "allowed_reusables": [pin.partition("@")[0]]})

    def test_configured_and_no_workflow_touched_lands(self):
        self.assertEqual(self.go(files=[{"filename": ".botvaerk/x.json"}])[0], "merge")

    def test_previous_name_of_a_file_is_judged(self):
        files = [{"filename": ".github/workflows/copy.yml", "status": "copied", "previous_filename": self.PATH}]
        with mock.patch.object(Fake, "file_text", lambda forge, path, ref: {
                ".botvaerk/config.json": self.CONFIG, self.PATH: self.BAD if ref == LandProtected.HEAD else None,
                ".github/workflows/copy.yml": self.GOOD if ref == LandProtected.HEAD else None}.get(path)):
            inner = LandProtected()
            with mock.patch.object(inner, "PATH", files):
                d, r = inner.go()
        self.assertEqual(d, "refuse")
        self.assertIn(f"{self.PATH} job a: environment is merge-bot", " ".join(r))

    def test_refusal_takes_the_label_and_comments(self):
        pr = make_pr(body="Built by: dev | Sonnet 5.5", head={"sha": LandProtected.HEAD, "ref": "feat", "repo": {"full_name": REPO}})
        forge = Fake(files=[{"filename": self.PATH}], pr=pr)
        forge.comments = {7: [LandProtected().qa()]}
        forge.texts = {(".botvaerk/config.json", "batch/x"): self.CONFIG, (self.PATH, LandProtected.HEAD): self.BAD}
        out = bot.run(forge, {"pull_request": {"number": 7}}, dict(CFG, land_protected=True), False)
        self.assertEqual(out[0]["decision"], "refuse")
        kinds = [w[0] for w in forge.writes]
        self.assertEqual(kinds, ["remove_label", "add_comment"])


class Checks(unittest.TestCase):
    def test_superseded_failure_then_success(self):
        runs = [run_(1, conclusion="failure", wf=1), run_(2, wf=1)]
        self.assertEqual(decide(Fake(runs=runs))[0], "merge")

    def test_newer_failure_after_success(self):
        runs = [run_(1, wf=1), run_(2, conclusion="failure", wf=1)]
        self.assertEqual(decide(Fake(runs=runs))[0], "refuse")

    def test_same_workflow_rerun_same_sha_success_after_failure(self):
        runs = [run_(5, conclusion="failure", wf=1, number=3), run_(4, wf=1, number=3)]
        runs = [(dict(runs[0][0], run_number=3), runs[0][1]), (dict(runs[1][0], run_number=4), runs[1][1])]
        self.assertEqual(decide(Fake(runs=runs))[0], "merge")

    def test_failed_check(self):
        d, r = decide(Fake(runs=[run_(1, conclusion="failure")]))
        self.assertEqual(d, "refuse")
        self.assertIn("concluded `failure`", r[0])

    def test_cancelled_and_timed_out_refuse(self):
        for c in ("cancelled", "timed_out", "skipped"):
            self.assertEqual(decide(Fake(runs=[run_(1, conclusion=c)]))[0], "refuse", c)

    def test_queued_or_running_waits(self):
        for st in ("queued", "in_progress"):
            d, r = decide(Fake(runs=[run_(1, status=st)]))
            self.assertEqual(d, "wait", st)
            self.assertIn(st, r[0])

    def test_rerun_in_progress_after_success_waits(self):
        d, _ = decide(Fake(runs=[run_(1), run_(2, status="in_progress")]))
        self.assertEqual(d, "wait")

    def test_failure_beats_wait(self):
        cfg = dict(CFG, required_checks=["build", "lint"])
        runs = [run_(1, name="build", conclusion="failure", wf=1), run_(2, name="lint", status="queued", wf=2)]
        self.assertEqual(decide(Fake(runs=runs), cfg)[0], "refuse")

    def test_same_name_two_workflows_one_fails(self):
        runs = [run_(1, wf=1), run_(2, conclusion="failure", wf=2)]
        self.assertEqual(decide(Fake(runs=runs))[0], "refuse")
        runs = [run_(1, conclusion="failure", wf=1), run_(2, wf=2)]
        self.assertEqual(decide(Fake(runs=runs))[0], "refuse")

    def test_same_name_two_workflows_both_succeed(self):
        self.assertEqual(decide(Fake(runs=[run_(1, wf=1), run_(2, wf=2)]))[0], "merge")

    def test_mergeable_null_waits_after_three_refetches(self):
        sleeps = []
        forge = Fake(pr=make_pr(mergeable=None))
        d, r = decide(forge, dict(CFG, sleep=sleeps.append))
        self.assertEqual(d, "wait")
        self.assertEqual(len(sleeps), 3)
        self.assertIn("not yet known", r[0])

    def test_mergeable_null_resolves_on_refetch(self):
        forge = Fake(pr=make_pr(mergeable=None))
        cfg = dict(CFG, sleep=lambda s: forge.pr.update(mergeable=True))
        self.assertEqual(decide(forge, cfg)[0], "merge")


class Scope(unittest.TestCase):
    def test_same_sha_two_prs_other_pr_run_ignored(self):
        # PR 8 (another branch) failed on the same SHA; it must not block PR 7, and its success must not help it.
        other = run_(2, conclusion="failure", wf=1, prs=(8,), branch="other")
        self.assertEqual(decide(Fake(runs=[run_(1, wf=1), other]))[0], "merge")
        d, r = decide(Fake(runs=[other]))
        self.assertEqual(d, "wait")

    def test_push_run_with_skipped_job_ignored(self):
        push = run_(2, conclusion="skipped", wf=1, event="push", prs=())
        self.assertEqual(decide(Fake(runs=[run_(1, wf=1), push]))[0], "merge")
        self.assertEqual(decide(Fake(runs=[push]))[0], "wait")

    def test_workflow_run_triggered_runs_ignored(self):
        wr = run_(2, conclusion="failure", wf=3, event="workflow_run")
        self.assertEqual(decide(Fake(runs=[run_(1, wf=1), wr]))[0], "merge")

    def test_fork_run_ignored(self):
        fork = run_(2, conclusion="failure", wf=1, repo="evil/r")
        self.assertEqual(decide(Fake(runs=[run_(1, wf=1), fork]))[0], "merge")
        fork_ok = run_(3, wf=1, repo="evil/r")
        self.assertEqual(decide(Fake(runs=[fork_ok]))[0], "wait")

    def test_match_by_head_branch_and_pull_request_target(self):
        r = run_(1, prs=(), branch="feat", event="pull_request_target")
        self.assertEqual(decide(Fake(runs=[r]))[0], "merge")

    def test_dispatch_run_counted_only_when_flag_on(self):
        d = run_(1, prs=(), branch="feat", event="workflow_dispatch")
        on = dict(CFG, accept_dispatch_runs=True)
        self.assertEqual(decide(Fake(runs=[d]), cfg=on)[0], "merge")
        self.assertEqual(decide(Fake(runs=[d]))[0], "wait")
        self.assertEqual(decide(Fake(runs=[d]), cfg=dict(CFG, accept_dispatch_runs=False))[0], "wait")

    def test_dispatch_failure_blocks_only_when_flag_on(self):
        ok = run_(1, wf=1)
        bad = run_(2, wf=2, conclusion="failure", prs=(), event="workflow_dispatch")
        self.assertEqual(decide(Fake(runs=[ok, bad]))[0], "merge")
        self.assertEqual(decide(Fake(runs=[ok, bad]), cfg=dict(CFG, accept_dispatch_runs=True))[0], "refuse")

    def test_dispatch_wrong_branch_fork_and_empty_ref_rejected(self):
        on = dict(CFG, accept_dispatch_runs=True)
        for kw in ({"branch": "other"}, {"repo": "evil/r"}, {"branch": ""}):
            d = run_(1, prs=(), event="workflow_dispatch", **kw)
            self.assertEqual(decide(Fake(runs=[d]), cfg=on)[0], "wait", kw)
        self.assertFalse(bot.in_scope(run_(1, prs=(), branch="", event="workflow_dispatch")[0], REPO, 7, "", True, head_sha="abc"))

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
            self.assertEqual(decide(Fake(runs=runs), cfg=on)[0], want, (first, last))
        # dispatch run that is itself unfinished: still a wait
        self.assertEqual(decide(Fake(runs=[run_(1), canc(2), run_(3, status="in_progress", **D)]), cfg=on)[0], "wait")

    def test_push_event_rejected_even_with_flag(self):
        push = run_(1, prs=(), event="push")
        self.assertEqual(decide(Fake(runs=[push]), cfg=dict(CFG, accept_dispatch_runs=True))[0], "wait")

    def test_in_scope_needs_the_head_sha(self):
        for event in ("pull_request", "pull_request_target", "workflow_dispatch"):
            run = run_(1, event=event)[0]
            self.assertTrue(bot.in_scope(run, REPO, 7, "feat", True, head_sha="abc"), event)
            for other in ("def", "", None):
                self.assertFalse(bot.in_scope(dict(run, head_sha=other), REPO, 7, "feat", True, head_sha="abc"), (event, other))
            self.assertFalse(bot.in_scope(run, REPO, 7, "feat", True, head_sha=""), event)

    def test_run_of_another_commit_is_never_judged(self):
        old = run_(1)
        old[0]["head_sha"] = "def"   # the query returned a run of another commit
        self.assertEqual(decide(Fake(runs=[old]))[0], "wait")

    def test_flag_off_in_scope_unchanged(self):
        d = run_(1, prs=(7,), event="workflow_dispatch")[0]
        self.assertFalse(bot.in_scope(d, REPO, 7, "feat", head_sha="abc"))
        self.assertTrue(bot.in_scope(d, REPO, 7, "feat", True, head_sha="abc"))

    def test_dispatch_by_human_ignored(self):
        on = dict(CFG, accept_dispatch_runs=True)
        d = run_(1, prs=(), event="workflow_dispatch", actor="mallory")
        self.assertEqual(decide(Fake(runs=[d]), cfg=on)[0], "wait")
        # human re-run of a bot dispatch: actor is the bot, triggering_actor is not
        rerun = run_(2, prs=(), event="workflow_dispatch")
        rerun[0]["triggering_actor"] = {"login": "mallory"}
        self.assertEqual(decide(Fake(runs=[rerun]), cfg=on)[0], "wait")
        # no actor info at all is not trusted
        anon = run_(3, prs=(), event="workflow_dispatch")
        anon[0].pop("actor"), anon[0].pop("triggering_actor")
        self.assertEqual(decide(Fake(runs=[anon]), cfg=on)[0], "wait")

    def test_rerun_of_bot_dispatch_by_human_counts(self):
        # seen in a private project: actor = the bot (original starter), triggering_actor = the human who clicked Re-run, attempt 2
        on = dict(CFG, accept_dispatch_runs=True)
        rerun = run_(1, prs=(), event="workflow_dispatch")
        rerun[0]["triggering_actor"] = {"login": "duroflex"}
        rerun[0]["run_attempt"] = 2
        self.assertTrue(bot.started_by_bot(rerun[0]))
        self.assertEqual(decide(Fake(runs=[rerun]), cfg=on)[0], "merge")

    def test_first_attempt_needs_bot_triggering_actor_and_actor(self):
        on = dict(CFG, accept_dispatch_runs=True)
        for attempt in (1, None, 0, "2", True):   # first attempt, missing, or malformed counts as attempt 1
            d = run_(1, prs=(), event="workflow_dispatch")
            d[0]["triggering_actor"] = {"login": "mallory"}
            if attempt is not None:
                d[0]["run_attempt"] = attempt
            self.assertFalse(bot.started_by_bot(d[0]), attempt)
            self.assertEqual(decide(Fake(runs=[d]), cfg=on)[0], "wait", attempt)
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
            self.assertEqual(decide(Fake(runs=[d]), cfg=on)[0], "wait", trigger)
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
        self.assertEqual(decide(Fake(runs=[d]), cfg=dict(CFG, accept_dispatch_runs=True))[0], "wait")

    def test_out_of_scope_pull_request_run_does_not_suppress_bot_dispatch(self):
        on = dict(CFG, accept_dispatch_runs=True)
        d = run_(1, wf=1, prs=(), event="workflow_dispatch", number=1)
        for kw in (dict(repo="fork/r"), dict(branch="other", prs=()), dict(prs=(8,), branch="other"),
                   dict(event="push", prs=())):
            bad = run_(2, wf=1, conclusion="failure", number=99, **kw)
            self.assertEqual(decide(Fake(runs=[bad, d]), cfg=on)[0], "merge", kw)
            self.assertEqual([r["id"] for r in bot.latest_runs([bad[0], d[0]], REPO, 7, "feat", True, head_sha="abc")], [1], kw)

    def test_dispatch_by_bot_counted_when_no_pull_request_run(self):
        d = run_(1, prs=(), event="workflow_dispatch", actor="github-actions[bot]")
        self.assertEqual(decide(Fake(runs=[d]), cfg=dict(CFG, accept_dispatch_runs=True))[0], "merge")

    def test_higher_dispatch_run_does_not_hide_failing_pull_request_run(self):
        on = dict(CFG, accept_dispatch_runs=True)
        bad = run_(1, wf=1, conclusion="failure")
        d = run_(2, wf=1, prs=(), event="workflow_dispatch", number=99)  # bot dispatch, higher run_number
        self.assertEqual(decide(Fake(runs=[bad, d]), cfg=on)[0], "refuse")
        self.assertEqual(decide(Fake(runs=[d, bad]), cfg=on)[0], "refuse")
        picked = bot.latest_runs([bad[0], d[0]], REPO, 7, "feat", True, head_sha="abc")
        self.assertEqual([r["id"] for r in picked], [1])
        # another workflow's dispatch run still counts (and its failure still blocks)
        other = run_(3, wf=2, conclusion="failure", prs=(), event="workflow_dispatch")
        self.assertEqual(decide(Fake(runs=[run_(1, wf=1), other]), cfg=on)[0], "refuse")

    def test_action_required_pr_run_ignored_dispatch_run_decides(self):
        on = dict(CFG, accept_dispatch_runs=True)
        parked = run_(1, wf=1, conclusion="action_required")
        parked[0]["conclusion"] = "action_required"
        d = run_(2, wf=1, prs=(), event="workflow_dispatch")
        self.assertEqual(decide(Fake(runs=[parked, d]), cfg=on)[0], "merge")
        bad = run_(2, wf=1, conclusion="failure", prs=(), event="workflow_dispatch")
        self.assertEqual(decide(Fake(runs=[parked, bad]), cfg=on)[0], "refuse")
        self.assertEqual([r["id"] for r in bot.latest_runs([parked[0], d[0]], REPO, 7, "feat", True, head_sha="abc")], [2])

    def test_action_required_alone_waits_not_refuses(self):
        parked = run_(1, conclusion="action_required")
        parked[0]["conclusion"] = "action_required"
        parked[1]["name"] = "other"  # no jobs in reality; never counts as a reported check
        for cfg in (CFG, dict(CFG, accept_dispatch_runs=True)):
            self.assertEqual(decide(Fake(runs=[parked]), cfg=cfg)[0], "wait")
        self.assertEqual(bot.latest_runs([parked[0]], REPO, 7, "feat", head_sha="abc"), [])

    def test_failed_pr_run_still_refuses_beside_action_required(self):
        bad = run_(1, wf=1, conclusion="failure")
        bad[0]["conclusion"] = "failure"
        parked = run_(2, wf=2, conclusion="action_required")
        parked[0]["conclusion"] = "action_required"
        self.assertEqual(decide(Fake(runs=[bad]))[0], "refuse")
        self.assertEqual(decide(Fake(runs=[bad, parked]))[0], "refuse")

    def test_failed_pr_run_then_newer_parked_run_same_workflow_refuses(self):
        bad = run_(1, wf=1, conclusion="failure")
        parked = run_(2, wf=1, conclusion="action_required")
        parked[0]["conclusion"] = "action_required"
        self.assertEqual(decide(Fake(runs=[bad, parked]))[0], "refuse")
        self.assertEqual(decide(Fake(runs=[parked, bad]))[0], "refuse")

    def test_cancelled_run_with_newer_parked_run_refuses_not_waits(self):
        old = run_(1, wf=1, conclusion="cancelled")
        parked = run_(2, wf=1, conclusion="action_required")
        parked[0]["conclusion"] = "action_required"
        self.assertFalse(bot.in_scope(parked[0], REPO, 7, "feat", head_sha="abc"))
        self.assertFalse(bot.superseded(old[0], [r for r in (old[0], parked[0]) if bot.in_scope(r, REPO, 7, "feat", head_sha="abc")]))
        self.assertEqual(decide(Fake(runs=[old, parked]))[0], "refuse")

    def test_flag_off_latest_run_selection_unchanged(self):
        old = run_(1, wf=1, conclusion="failure")
        new = run_(2, wf=1)  # a re-run of the pull_request workflow supersedes the failure, as before
        self.assertEqual(decide(Fake(runs=[old, new]))[0], "merge")
        d = run_(3, wf=1, prs=(), event="workflow_dispatch", number=99, conclusion="failure")
        self.assertEqual(decide(Fake(runs=[old, new, d]))[0], "merge")

    def test_env_only_flag(self):
        with mock.patch.object(bot, "run", return_value=[]) as m, \
             mock.patch.dict("os.environ", {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": REPO,
                                            "INPUT_ACCEPT_DISPATCH_RUNS": "true"}, clear=True), \
             mock.patch.object(bot, "GitHubForge"), mock.patch("builtins.open", mock.mock_open(read_data="{}")):
            bot.main(["--event-path", "e.json"])
            self.assertIs(m.call_args[0][2]["accept_dispatch_runs"], True)

    def test_cli_flag_and_env(self):
        for argv, want in ((["--accept-dispatch-runs", "true"], True), ([], False), (["--accept-dispatch-runs", "false"], False)):
            with mock.patch.object(bot, "run", return_value=[]) as m, \
                 mock.patch.dict("os.environ", {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": REPO}, clear=True), \
                 mock.patch.object(bot, "GitHubForge"), mock.patch("builtins.open", mock.mock_open(read_data="{}")):
                bot.main(argv + ["--event-path", "e.json"])
                self.assertIs(m.call_args[0][2]["accept_dispatch_runs"], want)

    def test_sha_query_requested(self):
        forge = Fake()
        decide(forge)
        self.assertIn(("check_runs", "abc"), forge.reads)


class Sanitising(unittest.TestCase):
    def test_code_strips_backticks_and_mentions(self):
        c = bot.code("a`b @user\nx")
        self.assertEqual(c, "`ab user x`")

    def test_comment_neutralises_file_names(self):
        evil = "toolkit/`@team` x.py"
        forge = Fake(files=[{"filename": evil}])
        bot.run(forge, {"pull_request": {"number": 7}}, CFG, False)
        body = next(w for w in forge.writes if w[0] == "add_comment")[2]
        self.assertNotIn("@", body)
        self.assertIn("`toolkit/team x.py`", body)


class Events(unittest.TestCase):
    def test_fork_ignored(self):
        pr = make_pr(head={"sha": "abc", "repo": {"full_name": "evil/r"}})
        forge = Fake(pr=pr)
        self.assertEqual(decide(forge)[0], "skip")
        res = bot.run(forge, {"pull_request": {"number": 7}}, CFG, False)
        self.assertEqual(res[0]["decision"], "skip")
        self.assertEqual(forge.writes, [])

    def test_deleted_fork_ignored(self):
        self.assertEqual(decide(pr=make_pr(head={"sha": "abc", "repo": None}))[0], "skip")

    def test_label_missing_skips_silently(self):
        forge = Fake(pr=make_pr(labels=[]))
        res = bot.run(forge, {"pull_request": {"number": 7}}, CFG, False)
        self.assertEqual(res[0]["decision"], "skip")
        self.assertEqual(forge.writes, [])

    def test_workflow_run_finds_pr_by_head_sha(self):
        forge = Fake()
        res = bot.run(forge, {"workflow_run": {"head_sha": "abc"}}, CFG, False)
        self.assertEqual(res[0]["decision"], "merge")
        other = Fake()
        other.labelled = []   # nothing labelled either: no PR for this event at all
        res = bot.run(other, {"workflow_run": {"head_sha": "other"}}, CFG, False)
        self.assertEqual(res[0]["decision"], "skip")


class ZeroJobRuns(unittest.TestCase):
    """A parked run turned failed by GitHub has no jobs and lists other PRs; it never counts."""

    def zero(self, i, wf=1, branch="feat", prs=(7, 8)):
        r = run_(i, wf=wf, conclusion="failure", branch=branch, prs=prs)
        r[0]["conclusion"] = "failure"
        return r

    def forge(self, runs, empty):
        forge = Fake(runs=runs)
        for i in empty:
            forge.jobs[i] = []
        return forge

    def test_zero_job_failure_newer_than_green_dispatch_merges(self):
        on = dict(CFG, accept_dispatch_runs=True)
        green = run_(1, wf=1, prs=(), event="workflow_dispatch", branch="feat")
        stale = self.zero(2)
        self.assertEqual(decide(self.forge([green, stale], [2]), cfg=on), ("merge", []))

    def test_zero_job_failure_on_main_branch_other_prs(self):
        on = dict(CFG, accept_dispatch_runs=True)
        green = run_(1, wf=1, prs=(), event="workflow_dispatch", branch="main")
        stale = self.zero(2, branch="main", prs=(391, 384))
        pr = make_pr(head={"sha": "abc", "ref": "main", "repo": {"full_name": REPO}})
        self.assertEqual(decide(self.forge([green, stale], [2]), cfg=on, pr=pr), ("merge", []))

    def test_real_failed_run_with_jobs_still_refuses(self):
        on = dict(CFG, accept_dispatch_runs=True)
        green = run_(1, wf=1, prs=(), event="workflow_dispatch")
        bad = run_(2, wf=1, conclusion="failure")
        bad[0]["conclusion"] = "failure"
        d, r = decide(Fake(runs=[green, bad]), cfg=on)
        self.assertEqual(d, "refuse")
        self.assertIn("concluded", r[0])

    def test_other_zero_job_conclusions_are_not_dropped(self):
        # startup_failure / cancelled / timed_out with 0 jobs next to an older green run: refuse like main
        for concl in ("startup_failure", "cancelled", "timed_out"):
            green = run_(1, wf=1)
            odd = self.zero(2, prs=(7,))
            odd[0]["conclusion"] = concl
            d, _ = decide(self.forge([green, odd], [2]))
            self.assertNotEqual(d, "merge", concl)
            self.assertEqual(d, "refuse", concl) if concl != "cancelled" else None

    def test_zero_job_startup_failure_alone_refuses(self):
        odd = self.zero(1, prs=(7,))
        odd[0]["conclusion"] = "startup_failure"
        self.assertEqual(decide(self.forge([odd], [1]))[0], "refuse")

    def test_queued_or_running_zero_job_pr_run_waits(self):
        on = dict(CFG, accept_dispatch_runs=True)
        for status in ("queued", "in_progress"):
            green = run_(1, wf=1, prs=(), event="workflow_dispatch", branch="feat")
            pending = run_(2, wf=1, status=status, prs=(7,))
            for concl in (None, "failure"):  # "failure" on an unfinished run is odd data: still never dropped
                pending[0]["conclusion"] = concl
                d, _ = decide(self.forge([green, pending], [2]), cfg=on)
                self.assertEqual(d, "wait", (status, concl))

    def test_zero_job_failed_dispatch_run_is_not_dropped(self):
        on = dict(CFG, accept_dispatch_runs=True)
        green = run_(1, wf=1, prs=(), event="workflow_dispatch", branch="feat")
        bad = run_(2, wf=1, prs=(), event="workflow_dispatch", branch="feat")
        bad[0]["conclusion"] = "failure"
        d, _ = decide(self.forge([green, bad], [2]), cfg=on)
        self.assertNotEqual(d, "merge")

    def test_out_of_scope_zero_job_failure_is_not_dropped_or_fetched(self):
        # another repository's run: not in scope, so its jobs are never read (the in_scope guard)
        other = self.zero(2, prs=(7,))
        other[0]["head_repository"] = {"full_name": "someone/else"}
        forge = self.forge([run_(1, wf=1), other], [2])
        decide(forge)
        self.assertNotIn(("run_jobs", 2), forge.reads)

    def test_zero_job_run_alone_waits(self):
        d, r = decide(self.forge([self.zero(1)], [1]))
        self.assertEqual((d, len(r)), ("wait", 1))

    def test_jobs_read_once_per_run_and_only_for_unsuccessful_runs(self):
        ok = run_(1, wf=1)
        stale = self.zero(2, wf=2)
        forge = self.forge([ok, stale], [2])
        decide(forge, cfg=dict(CFG, required_checks=["build"]))
        self.assertEqual(forge.reads.count(("run_jobs", 1)), 1)
        self.assertEqual(forge.reads.count(("run_jobs", 2)), 1)


class Sweep(unittest.TestCase):
    def test_schedule_event_sweeps_labelled_prs(self):
        forge = Fake()
        res = bot.run(forge, {"schedule": "*/15 * * * *"}, CFG, False)
        self.assertEqual([(r["pr"], r["decision"]) for r in res], [(7, "merge")])
        self.assertIn(("list_issues", "open", "merge:ready"), forge.reads)
        self.assertTrue(any(w[0] == "merge_pr" for w in forge.writes))

    def test_dispatch_without_pr_sweeps_every_labelled_pr(self):
        # the wake dispatches the bot without `pr` (one pending slot per concurrency group): it must cover all labelled PRs
        forge = Fake()
        forge.labelled = [{"number": 7, "pull_request": {}}, {"number": 8, "pull_request": {}}, {"number": 9}]
        res = bot.run(forge, {"inputs": {}}, CFG, False)
        self.assertEqual(len(res), 2)
        self.assertIn(("list_issues", "open", "merge:ready"), forge.reads)

    def test_sweep_skips_plain_issues_and_empty_is_skip(self):
        forge = Fake()
        forge.labelled = [{"number": 9}]
        res = bot.run(forge, {"inputs": None}, CFG, False)
        self.assertEqual(res[0]["decision"], "skip")
        self.assertEqual(forge.writes, [])

    def test_dispatch_input_pr_checks_only_that_pr(self):
        forge = Fake()
        res = bot.run(forge, {"inputs": {"pr": "7"}}, CFG, True)
        self.assertEqual(res[0]["decision"], "merge")
        self.assertEqual([r["pr"] for r in res], [7])   # the input PR is also the whole labelled set here

    def test_dispatch_input_pr_must_be_digits(self):
        for bad in ("7/../x", "+7", "7_0", "\u0667", "\u00b2", "1234567890", "-1", "7 8"):
            with self.assertRaises(ValueError, msg=bad):
                bot.find_prs(Fake(), {"inputs": {"pr": bad}})

    def test_sweep_error_on_one_pr_exits_zero_but_all_failing_exits_one(self):
        import io, json as _j, contextlib, tempfile
        def go(runs_fail):
            forge = Fake()
            forge.labelled = [{"number": 7, "pull_request": {}}, {"number": 9, "pull_request": {}}]
            orig_get = forge.get_pr
            def get(number):
                if number == 9 or (runs_fail and number == 7):
                    raise RuntimeError("boom")
                return orig_get(number)
            forge.get_pr = get
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
                _j.dump({"schedule": "x"}, f)
            env = {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": REPO}
            with mock.patch.dict(os.environ, env), mock.patch.object(bot, "GitHubForge", lambda *a, **k: forge), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return bot.main(["--event-path", f.name, "--required-checks", "build", "--target-branches", "batch/*",
                                 "--dry-run"])
        self.assertEqual(go(False), 0)
        self.assertEqual(go(True), 1)

    def test_dispatch_with_pr_still_judges_that_pr_when_the_label_listing_fails(self):
        forge = Fake()
        def list_issues(state="open", label=None):
            raise ForgeError(500, "boom")
        forge.list_issues = list_issues
        err = io.StringIO()
        with redirect_stderr(err):
            res = bot.run(forge, {"inputs": {"pr": "7"}}, CFG, True)
        self.assertEqual([(r["pr"], r["decision"]) for r in res], [(7, "merge")])
        self.assertIn("could not list", err.getvalue())

    def test_sweep_waiting_pr_stays_silent(self):
        forge = Fake(runs=[run_(1, status="in_progress")])
        res = bot.run(forge, {"schedule": "x"}, CFG, False)
        self.assertEqual(res[0]["decision"], "wait")
        self.assertEqual(forge.writes, [])


class Writes(unittest.TestCase):
    EVENT = {"pull_request": {"number": 7}}

    def test_merge_uses_sha_and_squash_then_dispatch(self):
        forge = Fake()
        bot.run(forge, self.EVENT, CFG, False)
        self.assertEqual(forge.writes, [("merge_pr", 7, "squash", "abc"), ("dispatch_workflow", "post.yml", "batch/x")])

    def test_dispatch_only_after_merge_and_not_on_failed_merge(self):
        forge = Fake()
        def merge_pr(number, method, sha):
            forge.writes.append(("merge_pr", number, method, sha))
            raise ForgeError(409, "sha changed")
        forge.merge_pr = merge_pr
        res = bot.run(forge, self.EVENT, CFG, False)
        self.assertEqual(res[0]["decision"], "error")
        self.assertEqual([w[0] for w in forge.writes], ["merge_pr"])

    def test_no_dispatch_on_refusal(self):
        forge = Fake(runs=[run_(1, conclusion="failure")])
        bot.run(forge, self.EVENT, CFG, False)
        self.assertFalse(any(w[0] in ("dispatch_workflow", "merge_pr") for w in forge.writes))

    def test_refusal_comments_with_footer_and_removes_label(self):
        forge = Fake(runs=[run_(1, conclusion="failure")])
        bot.run(forge, self.EVENT, CFG, False)
        (k1, n1, label), (k2, n2, body) = forge.writes
        self.assertEqual((k1, k2), ("remove_label", "add_comment"))
        self.assertEqual((n1, n2, label), (7, 7, "merge:ready"))
        self.assertTrue(body.endswith(bot.FOOTER))
        self.assertIn("concluded `failure`", body)

    def test_failing_label_removal_posts_no_comment(self):
        forge = Fake(runs=[run_(1, conclusion="failure")])
        refuse_write(forge, "remove_label", ForgeError(403, "forbidden"))
        res = bot.run(forge, self.EVENT, CFG, False)
        self.assertEqual(res[0]["decision"], "error")
        self.assertEqual([w[0] for w in forge.writes], ["remove_label"])

    def test_label_already_gone_still_comments(self):
        forge = Fake(runs=[run_(1, conclusion="failure")])
        refuse_write(forge, "remove_label", ForgeError(404, "gone"))
        bot.run(forge, self.EVENT, CFG, False)
        self.assertEqual([w[0] for w in forge.writes], ["remove_label", "add_comment"])

    def test_wait_is_silent_and_keeps_label(self):
        for runs in ([run_(1, status="queued")], [], [run_(1, name="other", status="in_progress")]):
            forge = Fake(runs=runs)
            res = bot.run(forge, self.EVENT, CFG, False)
            self.assertEqual(res[0]["decision"], "wait")
            self.assertEqual(forge.writes, [])

    def test_head_changed_before_merge_does_not_merge(self):
        forge = Fake()
        forge.fresh = make_pr(head={"sha": "new", "repo": {"full_name": REPO}})
        res = bot.run(forge, self.EVENT, CFG, False)
        self.assertEqual(res[0]["decision"], "refuse")
        self.assertFalse(any(w[0] == "merge_pr" for w in forge.writes))

    def test_base_changed_before_merge_does_not_merge(self):
        forge = Fake()
        forge.fresh = make_pr(base={"ref": "main", "repo": {"full_name": REPO}})
        bot.run(forge, self.EVENT, CFG, False)
        self.assertFalse(any(w[0] == "merge_pr" for w in forge.writes))

    def test_label_removed_or_draft_before_merge_refuses_with_comment(self):
        for fresh in (make_pr(labels=[]), make_pr(draft=True)):
            forge = Fake()
            forge.fresh = fresh
            res = bot.run(forge, self.EVENT, CFG, False)
            self.assertEqual(res[0]["decision"], "refuse")
            self.assertEqual([w[0] for w in forge.writes], ["remove_label", "add_comment"])

    def test_dispatch_failure_after_merge_is_merged_with_warning(self):
        forge = Fake()
        refuse_write(forge, "dispatch_workflow", ForgeError(404, "no workflow"))
        err = io.StringIO()
        with redirect_stderr(err):
            res = bot.run(forge, self.EVENT, CFG, False)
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
        forge = Fake()
        bot.find_prs = lambda a, e: [make_pr(number=7), make_pr(number=8)]
        self.addCleanup(lambda: setattr(bot, "find_prs", orig))
        def ev(a, pr, cfg):
            if pr["number"] == 7:
                raise KeyError("boom")
            return "skip", ["x"]
        with mock.patch.object(bot, "evaluate", ev):
            res = bot.run(forge, self.EVENT, CFG, False)
        self.assertEqual([r["decision"] for r in res], ["error", "skip"])
        self.assertIn("KeyError", res[0]["reasons"][0])

    def test_closed_pr_skipped_without_writes(self):
        forge = Fake(pr=make_pr(state="closed"))
        res = bot.run(forge, self.EVENT, CFG, False)
        self.assertEqual(res[0]["decision"], "skip")
        self.assertEqual(forge.writes, [])

    def test_label_removal_404_tolerated(self):
        forge = Fake(runs=[run_(1, conclusion="failure")])
        refuse_write(forge, "remove_label", ForgeError(404, "no label"))
        res = bot.run(forge, self.EVENT, CFG, False)
        self.assertEqual(res[0]["decision"], "refuse")
        self.assertEqual([w[0] for w in forge.writes], ["remove_label", "add_comment"])

    def test_error_on_one_pr_does_not_stop_others(self):
        forge = Fake()
        prs = [make_pr(number=7), make_pr(number=8)]
        bot.find_prs = lambda a, e: prs
        self.addCleanup(lambda: setattr(bot, "find_prs", orig))
        seen = []
        def ev(a, pr, cfg):
            seen.append(pr["number"])
            if pr["number"] == 7:
                raise ForgeError(500, "boom")
            return "skip", ["x"]
        orig_ev = bot.evaluate
        bot.evaluate = ev
        self.addCleanup(lambda: setattr(bot, "evaluate", orig_ev))
        res = bot.run(forge, self.EVENT, CFG, False)
        self.assertEqual(seen, [7, 8])
        self.assertEqual([r["decision"] for r in res], ["error", "skip"])

    def test_dry_run_does_no_writes(self):
        for runs in (None, [run_(1, conclusion="failure")]):
            forge = Fake(runs=runs)
            res = bot.run(forge, self.EVENT, CFG, True)
            self.assertEqual(forge.writes, [])
            self.assertIn(res[0]["decision"], ("merge", "refuse"))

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
                    mock.patch.object(bot, "GitHubForge", side_effect=AssertionError("API touched")), \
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
        forge = Fake(pr=pr)
        res = bot.run(forge, {"pull_request": {"number": 7}}, dict(CFG, merge_methods=rules), False)
        self.assertEqual(res[0]["decision"], "merge")
        kind, number, method, sha = forge.writes[0]
        self.assertEqual((kind, number, sha), ("merge_pr", 7, "abc"))
        return method

    def test_put_body_uses_matching_rule(self):
        self.assertEqual(self.put_body([self.RULE]), "merge")

    def test_put_body_squash_when_no_match_or_no_rules(self):
        self.assertEqual(self.put_body([self.RULE], head="feat"), "squash")
        self.assertEqual(self.put_body([]), "squash")

    def test_method_uses_fresh_head_ref(self):
        forge = Fake()  # event PR head ref "feat"
        forge.fresh = make_pr(head={"sha": "abc", "ref": "main", "repo": {"full_name": REPO}})
        bot.run(forge, {"pull_request": {"number": 7}}, dict(CFG, merge_methods=[self.RULE]), False)
        self.assertEqual(forge.writes[0][2], "merge")


class CloseIssues(unittest.TestCase):
    EVENT = {"pull_request": {"number": 7}}

    def forge(self, body, head_ref="claude/fix-5-x", base="batch/x", issues=None):
        forge = Fake(pr=make_pr(body=body, base={"ref": base, "repo": {"full_name": REPO}},
                                 head={"sha": "abc", "ref": head_ref, "repo": {"full_name": REPO}}))
        forge.issues = {5: {"state": "open"}, 6: {"state": "open"}} if issues is None else issues
        return forge

    def closed(self, forge):
        return [w[1] for w in forge.writes if w[0] == "close_issue"]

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
        forge = self.forge("Closes #5\n\nResolves #6")
        res = bot.run(forge, self.EVENT, CFG, False)
        self.assertEqual(res[0]["decision"], "merge")
        self.assertEqual(self.closed(forge), [5, 6])
        comment = next(w for w in forge.writes if w[:2] == ("add_comment", 5))
        self.assertIn(f"https://github.com/{REPO}/pull/7", comment[2])
        self.assertEqual(next(w for w in forge.writes if w[0] == "close_issue")[2], "completed")
        order = [w[0] for w in forge.writes]
        self.assertLess(order.index("merge_pr"), order.index("close_issue"))   # only after the merge

    def test_only_for_claude_prs_into_batch(self):
        for head, base in (("feat", "batch/x"), ("claude/fix-5-x", "rc/2026-12-10")):
            forge = self.forge("Closes #5", head_ref=head, base=base)
            bot.run(forge, self.EVENT, dict(CFG, target_branches=["batch/*", "rc/*"]), False)
            self.assertEqual(self.closed(forge), [], (head, base))

    def test_skips_closed_issues_prs_missing_issues_and_the_pr_itself(self):
        forge = self.forge("Closes #5 Closes #6 Closes #7 Closes #8 Closes #9", issues={
            5: {"state": "closed"}, 6: {"state": "open", "pull_request": {"url": "x"}}, 7: {"state": "open"},
            8: {"state": "open"}})
        res = bot.run(forge, self.EVENT, CFG, False)
        self.assertEqual(self.closed(forge), [8])
        self.assertEqual(res[0]["decision"], "merge")   # a missing #9 (404) is no warning

    def test_failure_to_close_is_a_warning_not_a_failed_merge(self):
        forge = self.forge("Closes #5 Closes #6")
        refuse_write(forge, "close_issue", ForgeError(403, "no"), when=lambda n, *a: n == 5)
        with redirect_stderr(io.StringIO()):
            res = bot.run(forge, self.EVENT, CFG, False)
        self.assertEqual(res[0]["decision"], "merged")
        self.assertIn("#5", res[0]["reasons"][0])
        self.assertIn(6, self.closed(forge))

    def test_dry_run_closes_nothing(self):
        forge = self.forge("Closes #5")
        bot.run(forge, self.EVENT, CFG, True)
        self.assertEqual(forge.writes, [])


class CancelledSuperseded(unittest.TestCase):
    def cancelled(self, i, **kw):
        r, j = run_(i, conclusion="cancelled", **kw)
        r["conclusion"] = "cancelled"
        return r, j

    ACCEPT = dict(CFG, accept_dispatch_runs=True)

    def test_cancelled_run_replaced_by_a_newer_in_scope_pr_run_waits(self):
        newer = run_(2, status="in_progress")
        d, r = decide(Fake(runs=[self.cancelled(1), newer]))
        self.assertEqual(d, "wait")

    def test_cancelled_pr_run_replaced_by_a_dispatch_run_in_progress_waits(self):
        newer = run_(2, status="in_progress", event="workflow_dispatch", prs=())
        d, r = decide(Fake(runs=[self.cancelled(1), newer]), self.ACCEPT)
        self.assertEqual(d, "wait")
        self.assertIn("still", r[0])  # the dispatch run is judged

    def test_cancelled_pr_run_replaced_by_a_completed_success_dispatch_run_passes(self):
        newer = run_(2, event="workflow_dispatch", prs=())
        self.assertEqual(decide(Fake(runs=[self.cancelled(1), newer]), self.ACCEPT)[0], "merge")

    def test_cancelled_pr_run_replaced_by_a_failed_dispatch_run_refuses(self):
        newer = run_(2, conclusion="failure", event="workflow_dispatch", prs=())
        d, r = decide(Fake(runs=[self.cancelled(1), newer]), self.ACCEPT)
        self.assertEqual(d, "refuse")
        self.assertIn("failure", r[0])

    def test_dispatch_run_not_accepted_cannot_replace_a_cancelled_run(self):
        # never wait for a run the bot would not read: refuse visibly, as before
        newer = run_(2, status="in_progress", event="workflow_dispatch", prs=())
        self.assertEqual(decide(Fake(runs=[self.cancelled(1), newer]))[0], "refuse")

    def test_dispatch_run_older_than_a_cancelled_pr_run_does_not_replace_it(self):
        old = run_(1, event="workflow_dispatch", prs=())
        self.assertEqual(decide(Fake(runs=[old, self.cancelled(2)]), self.ACCEPT)[0], "refuse")

    def test_dispatch_run_still_never_hides_a_live_pr_run(self):
        pr_run = run_(1, conclusion="failure")
        self.assertEqual(decide(Fake(runs=[pr_run, run_(2, event="workflow_dispatch", prs=())]), self.ACCEPT)[0], "refuse")

    def test_cancelled_run_with_nothing_newer_still_refuses(self):
        self.assertEqual(decide(Fake(runs=[self.cancelled(1)]))[0], "refuse")

    def test_cancelled_run_of_another_workflow_is_not_superseded(self):
        self.assertEqual(decide(Fake(runs=[self.cancelled(1, wf=1), run_(2, wf=2, name="other")]))[0], "refuse")

    def test_a_successful_newer_run_decides(self):
        self.assertEqual(decide(Fake(runs=[self.cancelled(1), run_(2)]))[0], "merge")

    def test_a_cancelled_newest_run_is_not_superseded(self):
        self.assertEqual(decide(Fake(runs=[run_(1), self.cancelled(2)]))[0], "refuse")


class CancelledTwin(unittest.TestCase):
    """#447: two runs started in the same second; GitHub cancelled the one with the higher number."""

    def run_at(self, i, second=5, started=None, sha="abc", **kw):
        r, j = run_(i, **kw)
        r.update(created_at=at(second), run_started_at=at(second if started is None else started), head_sha=sha,
                 conclusion=j["conclusion"])
        return r, j

    def cancelled(self, i=108, **kw):
        return self.run_at(i, conclusion="cancelled", **kw)

    def judge(self, *pairs, cfg=None):
        return decide(Fake(runs=list(pairs)), cfg)[0]

    def test_a_green_twin_passes(self):
        self.assertEqual(self.judge(self.run_at(107), self.cancelled()), "merge")

    def test_a_running_twin_is_a_wait(self):
        for status in ("queued", "in_progress"):
            self.assertEqual(self.judge(self.run_at(107, status=status), self.cancelled()), "wait", status)

    def test_a_red_twin_is_refused_whatever_the_other_twins_say(self):
        for bad in ("failure", "timed_out", "skipped"):
            red = self.run_at(106, conclusion=bad)
            for other in (self.run_at(107), self.run_at(107, status="in_progress")):
                d, r = decide(Fake(runs=[red, other, self.cancelled()]))
                self.assertEqual(d, "refuse", bad)
                self.assertIn(bad, r[0])

    def test_without_a_twin_the_cancelled_run_is_refused(self):
        cases = {"another second": {"second": 4}, "started later (a re-run)": {"started": 9},
                 "another head": {"sha": "old"}, "another workflow": {"wf": 2, "name": "other"},
                 "another event": {"event": "pull_request_target"}, "another PR": {"prs": (8,), "branch": "x"},
                 "cancelled too": {"conclusion": "cancelled"}}
        for name, kw in cases.items():
            self.assertEqual(self.judge(self.run_at(107, **kw), self.cancelled()), "refuse", name)

    def test_the_twin_holds_for_dispatch_runs(self):
        kw = {"event": "workflow_dispatch", "prs": ()}
        self.assertEqual(self.judge(self.run_at(107, **kw), self.cancelled(**kw),
                                    cfg=dict(CFG, accept_dispatch_runs=True)), "merge")

    def test_a_green_pr_twin_does_not_hide_a_newer_dispatch_run(self):
        newer = self.run_at(109, second=6, conclusion="failure", event="workflow_dispatch", prs=())
        self.assertEqual(self.judge(self.run_at(107), self.cancelled(), newer,
                                    cfg=dict(CFG, accept_dispatch_runs=True)), "refuse")


class MultiFake(FakeForge):
    """Several open merge:ready PRs, each with its own head sha and runs. specs: {number: (runs, files)}; all PRs target batch/x."""

    def __init__(self, specs, labelled=None, unlabelled=()):
        self.specs, self.unlabelled = specs, set(unlabelled)
        prs = {n: make_pr(number=n, head={"sha": f"sha{n}", "ref": f"feat{n}", "repo": {"full_name": REPO}},
                          labels=[] if n in self.unlabelled else [{"name": "merge:ready"}]) for n in specs}
        pairs = [p for rs, _ in specs.values() for p in rs]
        super().__init__(
            prs=prs, repo=REPO, files={n: files for n, (_, files) in specs.items()},
            runs={f"sha{n}": on_head([r for r, _ in rs], f"sha{n}") for n, (rs, _) in specs.items()},
            jobs={r["id"]: [j for r2, j in pairs if r2["id"] == r["id"]] for r, _ in pairs})
        self.labelled = [{"number": n, "pull_request": {}} for n in (labelled if labelled is not None else specs)
                         if n not in self.unlabelled]

    labelled = Fake.labelled

    def compare(self, base, head):
        return {"status": "behind", "ahead_by": 0}


def green(n, **kw):
    """(runs, files) for PR n: one green `build` run in scope (ids unique per PR)."""
    return ([run_(n, prs=(n,), branch=f"feat{n}", **kw)], [{"filename": "src/a.py"}])


class EveryRunSweeps(unittest.TestCase):
    """All bot runs share one concurrency group (one running + ONE pending run; a newer run replaces the pending one),
    so a narrow run must cover every labelled PR or a green PR waits for the next wake."""

    def go(self, event, specs=None, **kw):
        forge = MultiFake(specs or {7: green(7), 8: green(8), 9: green(9)}, **kw)
        return forge, bot.run(forge, event, CFG, False)

    def merged(self, res):
        return sorted(r["pr"] for r in res if r["decision"] == "merge")

    def test_each_event_kind_evaluates_every_labelled_pr(self):
        events = {"workflow_run": {"workflow_run": {"head_sha": "sha7"}}, "labeled": {"pull_request": {"number": 7}},
                  "schedule": {"schedule": "x"}, "dispatch": {"inputs": {}}, "dispatch_pr": {"inputs": {"pr": "7"}}}
        for name, event in events.items():
            forge, res = self.go(event)
            self.assertEqual([r["pr"] for r in res], [7, 8, 9], name)
            self.assertEqual(self.merged(res), [7, 8, 9], name)

    def test_narrow_workflow_run_does_not_strand_a_green_pr(self):
        # the lost wake: the surviving run is for PR 9's checks, PR 8 was green and labelled the whole time
        forge, res = self.go({"workflow_run": {"head_sha": "sha9"}})
        self.assertIn(8, [r["pr"] for r in res])
        self.assertEqual([r["pr"] for r in res][0], 9)   # the event's own PR comes first

    def test_event_pr_and_sweep_are_deduplicated(self):
        forge, res = self.go({"pull_request": {"number": 8}})
        self.assertEqual(sorted(r["pr"] for r in res), [7, 8, 9])
        with_fake = MultiFake({7: green(7), 8: green(8), 9: green(9)})
        bot.find_prs(with_fake, {"pull_request": {"number": 8}})
        self.assertEqual(with_fake.reads.count(("get_pr", 8)), 1)   # read once for event and sweep together
        self.assertEqual(sum(1 for w in forge.writes if w[:2] == ("merge_pr", 8)), 1)

    def test_event_pr_without_label_is_skipped_and_sweep_still_runs(self):
        forge, res = self.go({"workflow_run": {"head_sha": "sha7"}}, unlabelled=(7,))
        self.assertEqual([(r["pr"], r["decision"]) for r in res], [(7, "skip"), (8, "merge"), (9, "merge")])

    def test_one_failing_pr_does_not_stop_the_others(self):
        specs = {7: green(7), 8: green(8), 9: green(9)}
        forge = MultiFake(specs)
        fail_read(forge, "get_pr", RuntimeError("boom"), when=lambda n: n == 8)
        res = bot.run(forge, {"workflow_run": {"head_sha": "sha7"}}, CFG, False)
        self.assertEqual({r["pr"]: r["decision"] for r in res}, {7: "merge", 8: "error", 9: "merge"})
        self.assertTrue([r for r in res if r["pr"] == 8][0]["sweep_only"])

    def test_waiting_swept_pr_stays_silent_and_failing_one_is_refused_label_first(self):
        specs = {7: green(7), 8: ([run_(8, prs=(8,), branch="feat8", status="in_progress")], [{"filename": "a"}]),
                 9: green(9, conclusion="failure")}
        forge, res = self.go({"workflow_run": {"head_sha": "sha7"}}, specs)
        self.assertEqual({r["pr"]: r["decision"] for r in res}, {7: "merge", 8: "wait", 9: "refuse"})
        self.assertFalse([w for w in forge.writes if w[1] == 8])
        w9 = [w[0] for w in forge.writes if w[1] == 9]
        self.assertEqual(w9, ["remove_label", "add_comment"])   # label removed before the comment

    def test_cap_keeps_event_pr_and_warns_visibly(self):
        specs = {n: green(n) for n in range(1, 8)}
        forge = MultiFake(specs)
        err = io.StringIO()
        with redirect_stderr(err):
            prs = bot.find_prs(forge, {"workflow_run": {"head_sha": "sha7"}}, max_prs=4)
        self.assertEqual([p["number"] for p in prs], [7, 1, 2, 3])
        self.assertIn("::warning::", err.getvalue())
        self.assertIn("#4", err.getvalue())
        self.assertNotIn(("get_pr", 5), forge.reads)   # cut PRs are not even read: the API cost is bounded
        self.assertEqual(bot.MAX_PRS, 25)

    def test_under_the_cap_no_warning(self):
        err = io.StringIO()
        with redirect_stderr(err):
            bot.find_prs(MultiFake({7: green(7), 8: green(8)}), {"inputs": {}})
        self.assertEqual(err.getvalue(), "")

    def test_listing_failure_is_a_warning_for_an_event_run_but_fatal_for_a_pure_sweep(self):
        forge = MultiFake({7: green(7)})
        fail_read(forge, "list_issues", ForgeError(500, "x"))
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual([p["number"] for p in bot.find_prs(forge, {"pull_request": {"number": 7}})], [7])
        self.assertIn("could not list", err.getvalue())
        with self.assertRaises(ForgeError):
            bot.find_prs(forge, {"schedule": "x"})

    def test_event_run_fails_for_its_own_pr_but_not_for_a_swept_in_one(self):
        def go(broken):
            forge = MultiFake({7: green(7), 8: green(8)})
            fail_read(forge, "get_pr", RuntimeError("boom"), when=lambda n: n == broken)
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
                json.dump({"workflow_run": {"head_sha": "sha7"}}, f)
            env = {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": REPO}
            with mock.patch.dict(os.environ, env), mock.patch.object(bot, "GitHubForge", lambda *a, **k: forge), \
                    redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                return bot.main(["--event-path", f.name, "--required-checks", "build", "--target-branches", "batch/*",
                                 "--dry-run"])
        self.assertEqual(go(8), 0)   # PR 8 only swept in
        self.assertEqual(go(7), 1)   # the event's own PR


class SweptInOtherBase(unittest.TestCase):
    """#196: a PR only swept in (not named by the event) whose base is outside target_branches belongs to another bot."""

    def go(self, event, base="next"):
        forge = MultiFake({7: green(7), 8: green(8)})
        forge.prs[8]["base"] = {"ref": base, "repo": {"full_name": REPO}}
        return forge, bot.run(forge, event, CFG, False)

    def test_swept_in_pr_on_next_is_skipped_label_kept_no_comment(self):
        forge, res = self.go({"workflow_run": {"head_sha": "sha7"}})
        self.assertEqual({r["pr"]: r["decision"] for r in res}, {7: "merge", 8: "skip"})
        self.assertFalse([w for w in forge.writes if w[1] == 8])
        self.assertNotIn(("pr_files", 8), forge.reads)   # nothing else was read for it

    def test_swept_in_pr_on_main_is_skipped_too(self):
        forge, res = self.go({"schedule": "x"}, base="main")
        self.assertEqual({r["pr"]: r["decision"] for r in res}, {7: "merge", 8: "skip"})
        self.assertFalse([w for w in forge.writes if w[1] == 8])

    def test_event_pr_on_a_non_target_base_is_skipped_label_kept_no_comment(self):
        # PR 223 into `next`: the batch bot must not strip merge:ready, the next bot needs it.
        forge = MultiFake({7: green(7)})
        forge.prs[7]["base"] = {"ref": "next", "repo": {"full_name": REPO}}
        res = bot.run(forge, {"workflow_run": {"head_sha": "sha7"}}, dict(CFG, target_branches=["batch/*", "rc/*"]), False)
        self.assertEqual(res[0]["decision"], "skip")
        self.assertFalse([w for w in forge.writes if w[1] == 7])

    def test_event_pr_on_main_is_still_refused(self):
        forge = MultiFake({7: green(7)})
        forge.prs[7]["base"] = {"ref": "main", "repo": {"full_name": REPO}}
        res = bot.run(forge, {"workflow_run": {"head_sha": "sha7"}}, CFG, False)
        self.assertEqual(res[0]["decision"], "refuse")

    def test_swept_in_pr_on_a_target_base_is_still_judged(self):
        forge, res = self.go({"workflow_run": {"head_sha": "sha7"}}, base="batch/y")
        self.assertEqual({r["pr"]: r["decision"] for r in res}, {7: "merge", 8: "merge"})


class ApiBudget(unittest.TestCase):
    """GITHUB_TOKEN allows 1000 REST requests/hour/repo and every bot run sweeps: a swept-in PR that only waits must be
    cheap, one that failed must still be refused, and the event's own PR is always judged in full."""

    def waiting(self, **kw):
        return ([run_(8, prs=(8,), branch="feat8", status="in_progress", **kw)], [{"filename": "a"}])

    def test_waiting_swept_in_pr_costs_at_most_two_reads(self):
        forge = MultiFake({7: green(7), 8: self.waiting()})
        pr8 = forge.prs[8]
        pr8["_sweep_only"] = True
        before = len(forge.reads)
        self.assertEqual(bot.evaluate(forge, pr8, CFG)[0], "wait")
        reads = forge.reads[before:]
        self.assertLessEqual(len(reads), 2, reads)
        self.assertEqual(reads[0], ("check_runs", "sha8"))
        self.assertFalse([g for g in reads if g[0] in ("run_jobs", "pr_files", "default_branch")], reads)

    def test_swept_in_pr_with_no_run_yet_waits_cheaply(self):
        forge = MultiFake({7: green(7), 8: ([], [{"filename": "a"}])})
        forge.prs[8]["_sweep_only"] = True
        before = len(forge.reads)
        self.assertEqual(bot.evaluate(forge, forge.prs[8], CFG)[0], "wait")
        self.assertLessEqual(len(forge.reads) - before, 2)

    def test_event_pr_is_still_evaluated_fully(self):
        forge = MultiFake({7: ([run_(7, prs=(7,), branch="feat7", status="in_progress")], [{"filename": "a"}]),
                        8: self.waiting()})
        prs = bot.find_prs(forge, {"workflow_run": {"head_sha": "sha7"}})
        self.assertTrue(prs[0]["_event"] and not prs[0].get("_sweep_only"))
        self.assertTrue(prs[1]["_sweep_only"])
        forge.reads.clear()
        for p in prs:
            bot.evaluate(forge, p, CFG)
        self.assertTrue([g for g in forge.reads if g[0] == "run_jobs"], "the event PR reads its jobs")
        self.assertTrue([g for g in forge.reads if g == ("pr_files", 7)], "the event PR reads its files")
        self.assertFalse([g for g in forge.reads if g in (("pr_files", 8), ("run_jobs", 8))], "the swept PR does not")

    def test_swept_in_pr_with_a_completed_failed_run_is_refused_even_beside_a_running_one(self):
        runs = [run_(8, prs=(8,), branch="feat8", conclusion="failure"),
                run_(9, prs=(8,), branch="feat8", status="in_progress", wf=2, name="other")]
        forge = MultiFake({7: green(7), 8: (runs, [{"filename": "a"}])})
        res = bot.run(forge, {"workflow_run": {"head_sha": "sha7"}}, CFG, False)
        self.assertEqual({r["pr"]: r["decision"] for r in res}, {7: "merge", 8: "refuse"})
        self.assertEqual([w[0] for w in forge.writes if w[1] == 8], ["remove_label", "add_comment"])

    def test_cheap_path_never_merges(self):
        # a swept-in PR whose runs are all green is judged in full (and may merge); the cheap path only returns wait
        forge = MultiFake({7: green(7), 8: green(8)})
        res = bot.run(forge, {"workflow_run": {"head_sha": "sha7"}}, CFG, False)
        self.assertEqual({r["pr"]: r["decision"] for r in res}, {7: "merge", 8: "merge"})
        forge = MultiFake({7: green(7), 8: self.waiting()})
        res = bot.run(forge, {"workflow_run": {"head_sha": "sha7"}}, CFG, False)
        self.assertFalse([w for w in forge.writes if w[1] == 8])

    def test_cheap_path_does_not_merge_when_all_runs_are_green_but_the_pr_is_unmergeable(self):
        # run-level conclusion "success" on every completed run: the cheap path must not return merge by itself; the
        # full path still refuses a draft and a protected path
        def swept(**kw):
            specs = {7: green(7), 8: green(8, run_conclusion="success")}
            if "files" in kw:
                specs[8] = (specs[8][0], kw.pop("files"))
            forge = MultiFake(specs)
            forge.prs[8].update(kw)
            forge.prs[8]["_sweep_only"] = True
            return forge
        for label, kw in (("draft", {"draft": True}), ("protected path", {"files": [{"filename": "toolkit/x.py"}]})):
            forge = swept(**kw)
            self.assertEqual(bot.evaluate(forge, forge.prs[8], CFG)[0], "refuse", label)
        forge = swept()
        self.assertEqual(bot.evaluate(forge, forge.prs[8], CFG)[0], "merge")   # control: otherwise mergeable

    def test_runs_read_is_reused_by_the_full_evaluation(self):
        forge = MultiFake({7: green(7), 8: green(8)})
        bot.run(forge, {"workflow_run": {"head_sha": "sha7"}}, CFG, True)
        self.assertEqual(forge.reads.count(("check_runs", "sha8")), 1)

    def test_caps_event_runs_ten_and_sweeps_twenty_five(self):
        self.assertEqual((bot.EVENT_MAX_PRS, bot.MAX_PRS), (10, 25))
        specs = {n: green(n) for n in range(1, 41)}
        err = io.StringIO()
        with redirect_stderr(err):
            ev = bot.find_prs(MultiFake(specs), {"workflow_run": {"head_sha": "sha40"}})
            sw = bot.find_prs(MultiFake(specs), {"schedule": "x"})
            dp = bot.find_prs(MultiFake(specs), {"inputs": {}})
        self.assertEqual(len(ev), 10)
        self.assertEqual(ev[0]["number"], 40)   # the event's own PR is always kept
        self.assertEqual(len(sw), 25)
        self.assertEqual(len(dp), 25)
        self.assertIn("::warning::", err.getvalue())


class EventErrors(unittest.TestCase):
    def main(self, event, broken):
        forge = MultiFake({7: green(7), 8: green(8)})
        # the failure happens while EVALUATING the PR (not while reading it)
        fail_read(forge, "check_runs", RuntimeError("runs boom"), when=lambda sha: sha == f"sha{broken}")
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(event, f)
        env = {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": REPO}
        with mock.patch.dict(os.environ, env), mock.patch.object(bot, "GitHubForge", lambda *a, **k: forge), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return bot.main(["--event-path", f.name, "--required-checks", "build", "--target-branches", "batch/*",
                             "--dry-run"])

    def test_dispatch_with_pr_fails_when_that_pr_errors_even_if_a_swept_pr_succeeds(self):
        self.assertEqual(self.main({"inputs": {"pr": "7"}}, 7), 1)
        self.assertEqual(self.main({"inputs": {"pr": "7"}}, 8), 0)   # only the swept-in PR broke
        self.assertEqual(self.main({"inputs": {}}, 8), 0)            # pure sweep: one of two broke
        self.assertEqual(self.main({"pull_request": {"number": 7}}, 7), 1)

    def test_event_pr_error_inside_the_run_is_flagged_event_not_sweep_only(self):
        forge = MultiFake({7: green(7), 8: green(8)})
        res = bot.run(forge, {"inputs": {"pr": "7"}}, CFG, True)
        self.assertNotIn("sweep_only", [r for r in res if r["pr"] == 7][0])
        self.assertTrue([r for r in res if r["pr"] == 8][0]["sweep_only"])

    def test_event_run_with_no_matching_pr_is_a_skip_when_listing_fails(self):
        forge = MultiFake({7: green(7)})
        fail_read(forge, "list_issues", ForgeError(500, "x"))
        err = io.StringIO()
        with redirect_stderr(err):
            res = bot.run(forge, {"workflow_run": {"head_sha": "nomatch"}}, CFG, True)   # e.g. a push run on main
        self.assertEqual([(r["pr"], r["decision"]) for r in res], [(None, "skip")])
        self.assertIn("could not list", err.getvalue())
        with self.assertRaises(ForgeError):
            bot.run(forge, {"schedule": "x"}, CFG, True)

    def test_refusal_comment_failure_after_label_removal_warns_naming_the_pr(self):
        forge = Fake()
        fail_read(forge, "add_comment", ForgeError(403, "no"))
        err = io.StringIO()
        with redirect_stderr(err), self.assertRaises(ForgeError):
            bot.refuse(forge, make_pr(), ["required check `build` concluded `failure`"])
        self.assertIn("::warning::PR 7", err.getvalue())
        self.assertIn("concluded", err.getvalue())
        self.assertEqual([w[0] for w in forge.writes], ["remove_label"])


class WorkflowPermissions(unittest.TestCase):
    """close_linked_issues writes to the issues API (comment + PATCH state), which needs `issues: write` on the job and
    on every caller (their top level is `permissions: {}`). A missing right is a 403 the bot only logs as a warning."""
    ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
    FILES = (".github/workflows/reusable-merge-bot.yml", "examples/merge-bot/merge-bot-caller.yml")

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
        self.assertIn("forge.add_comment(issue", src)
        self.assertIn("forge.close_issue(issue", src)
        for name in ("add_comment", "close_issue"):   # and the adapter sends both to the issues API
            self.assertIn("/issues/", inspect.getsource(getattr(GitHubForge, name)), name)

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

    def forge(self, files=PROT, runs=None, **kw):
        return Fake(pr=sync_pr(**kw), files=files, runs=runs)

    def assert_refused(self, forge, cfg=CFG):
        d, r = decide(forge, cfg)
        self.assertEqual(d, "refuse")
        self.assertTrue(any("decide how PRs are judged" in x for x in r), r)
        res = bot.run(forge, self.EVENT, cfg, False)
        self.assertEqual(res[0]["decision"], "refuse")
        self.assertFalse([w for w in forge.writes if w[0] == "merge_pr"], "must not merge")

    def test_positive_merges_with_merge_commit(self):
        forge = self.forge()
        self.assertEqual(decide(forge), ("merge", []))
        forge = self.forge()
        res = bot.run(forge, self.EVENT, CFG, False)
        self.assertEqual(res[0]["decision"], "merge")
        self.assertEqual(forge.writes[0], ("merge_pr", 7, "merge", SHA))

    def test_positive_identical_status(self):
        forge = self.forge()
        forge.cmp = {"status": "identical", "ahead_by": 0}
        self.assertEqual(decide(forge)[0], "merge")

    def test_merge_method_is_merge_even_with_squash_rule_and_no_rules(self):
        for rules in ([], [{"base": "batch/*", "head": "main", "method": "squash"}]):
            forge = self.forge()
            bot.run(forge, self.EVENT, dict(CFG, merge_methods=rules), False)
            self.assertEqual(forge.writes[0][2], "merge", rules)

    def test_ordinary_pr_keeps_squash(self):
        forge = Fake()
        bot.run(forge, self.EVENT, CFG, False)
        self.assertEqual(forge.writes[0][2], "squash")

    def test_other_rules_unchanged_failed_check(self):
        d, _ = decide(self.forge(runs=[run_(1, conclusion="failure", branch="main")]))
        self.assertEqual(d, "refuse")

    def test_other_rules_unchanged_conflict_draft_label(self):
        self.assertEqual(decide(self.forge(mergeable=False))[0], "refuse")
        self.assertEqual(decide(self.forge(draft=True))[0], "refuse")
        self.assertEqual(decide(self.forge(labels=[]))[0], "skip")

    def test_sync_touching_no_protected_path_still_merges_with_merge_commit(self):
        for files in ([{"filename": "a.md"}], []):
            forge = self.forge(files=files)
            res = bot.run(forge, self.EVENT, CFG, False)
            self.assertEqual(res[0]["decision"], "merge")
            self.assertEqual(forge.writes[0],
                             ("merge_pr", 7, "merge", SHA))

    def test_sync_without_protected_files_unchanged(self):
        self.assertEqual(decide(self.forge(files=[{"filename": "a.md"}]))[0], "merge")

    def test_abuse_fork_pr_with_main_head(self):
        d, r = decide(self.forge(head_repo="evil/r"))
        self.assertEqual(d, "skip")
        forge = self.forge(head_repo="evil/r")
        bot.run(forge, self.EVENT, CFG, False)
        self.assertEqual(forge.writes, [])

    def test_abuse_base_repo_other(self):
        self.assertEqual(decide(self.forge(base_repo="evil/r"))[0], "skip")

    def test_abuse_human_author_with_head_main(self):
        self.assert_refused(self.forge(user={"login": "mallory", "type": "User"}))

    def test_abuse_bot_login_but_user_type(self):
        self.assert_refused(self.forge(user={"login": "github-actions[bot]", "type": "User"}))

    def test_abuse_bot_type_but_other_login(self):
        self.assert_refused(self.forge(user={"login": "dependabot[bot]", "type": "Bot"}))
        self.assert_refused(self.forge(user={"login": "github-actions", "type": "Bot"}))

    def test_abuse_missing_user(self):
        self.assert_refused(self.forge(user=None))

    def test_abuse_bot_authored_other_branch(self):
        self.assert_refused(self.forge(head_ref="claude/feat-1-x"))
        self.assert_refused(self.forge(head_ref="release"))
        self.assert_refused(self.forge(head_ref="main2"))

    def test_abuse_head_ahead_of_main(self):
        forge = self.forge()
        forge.cmp = {"status": "ahead", "ahead_by": 1, "behind_by": 0}
        self.assert_refused(forge)

    def test_abuse_head_diverged(self):
        forge = self.forge()
        forge.cmp = {"status": "diverged", "ahead_by": 2, "behind_by": 5}
        self.assert_refused(forge)

    def test_abuse_behind_but_ahead_by_nonzero(self):
        forge = self.forge()
        forge.cmp = {"status": "behind", "ahead_by": 1}
        self.assert_refused(forge)
        forge.cmp = {"status": "identical"}   # ahead_by missing
        self.assert_refused(forge)

    def test_abuse_compare_not_a_known_status(self):
        forge = self.forge()
        forge.cmp = {}
        self.assert_refused(forge)

    def test_abuse_short_or_odd_sha_never_reaches_compare(self):
        for sha in ("abc", "main", "../x", SHA.upper(), SHA + "0"):
            forge = self.forge(sha=sha)
            forge.cmp = {"status": "identical", "ahead_by": 0}
            self.assert_refused(forge)
            self.assertFalse([g for g in forge.reads if g[0] == "compare"], sha)

    def test_abuse_base_is_default_branch(self):
        cfg = dict(CFG, target_branches=["*"])
        d, r = decide(self.forge(base="main"), cfg)
        self.assertEqual(d, "refuse")
        self.assertIn("never merged", r[0])

    def test_abuse_base_not_in_targets(self):
        d, r = decide(self.forge(base="feature/x"))
        self.assertEqual(d, "skip")   # never merged, and left alone for the bot that owns that base
        self.assertTrue(any("target_branches" in x for x in r))

    def test_abuse_custom_default_branch_name(self):
        forge = Fake(pr=sync_pr(head_ref="main"), files=PROT, default="trunk")
        self.assert_refused(forge)

    def test_sync_with_custom_default_branch(self):
        forge = Fake(pr=sync_pr(head_ref="trunk"), files=PROT, default="trunk")
        self.assertEqual(decide(forge)[0], "merge")
        self.assertIn(("compare", "trunk", SHA), forge.reads)

    def test_compare_uses_main_as_base_and_head_sha(self):
        forge = self.forge()
        decide(forge)
        self.assertIn(("compare", "main", SHA), forge.reads)

    def test_toctou_head_moved_before_merge(self):
        forge = self.forge()
        forge.fresh = sync_pr(sha="b" * 40)
        res = bot.run(forge, self.EVENT, CFG, False)
        self.assertEqual(res[0]["decision"], "refuse")
        self.assertFalse([w for w in forge.writes if w[0] == "merge_pr"])

    def test_toctou_no_longer_ancestor_at_merge(self):
        forge = self.forge()
        orig_compare = forge.compare
        calls = []

        def compare(base, head):
            calls.append((base, head))
            if len(calls) > 1:   # evaluate saw an ancestor; main rewound / head not an ancestor by merge time
                return {"status": "diverged", "ahead_by": 1}
            return orig_compare(base, head)
        forge.compare = compare
        res = bot.run(forge, self.EVENT, CFG, False)
        self.assertEqual(len(calls), 2)
        self.assertEqual(res[0]["decision"], "refuse")
        self.assertFalse([w for w in forge.writes if w[0] == "merge_pr"])
        self.assertIn("pure main", next(w for w in forge.writes if w[0] == "add_comment")[2])

    def test_toctou_author_or_head_ref_changed_at_merge(self):
        for fresh in (sync_pr(user={"login": "mallory", "type": "User"}), sync_pr(head_ref="feat")):
            forge = self.forge()
            forge.fresh = fresh
            res = bot.run(forge, self.EVENT, CFG, False)
            self.assertEqual(res[0]["decision"], "refuse")
            self.assertFalse([w for w in forge.writes if w[0] == "merge_pr"])

    def test_put_carries_evaluated_sha(self):
        forge = self.forge()
        bot.run(forge, self.EVENT, CFG, False)
        self.assertEqual(forge.writes[0][3], SHA)

    def test_sync_closes_no_issues(self):
        forge = self.forge()
        forge.pr["body"] = "Closes #5"
        bot.run(forge, self.EVENT, CFG, False)
        self.assertEqual([w for w in forge.writes if w[0] == "close_issue"], [])


class PureSyncDirect(unittest.TestCase):
    """pure_sync is also called on the fresh PR at merge time, so each guard is pinned on its own."""

    def ok(self, **kw):
        return bot.pure_sync(Fake(pr=sync_pr(**kw)), sync_pr(**kw), CFG)[0]

    def test_positive(self):
        self.assertTrue(self.ok())

    def test_fork_head_repo(self):
        self.assertFalse(self.ok(head_repo="evil/r"))
        self.assertFalse(self.ok(head_repo=None))

    def test_other_base_repo(self):
        self.assertFalse(self.ok(base_repo="evil/r"))

    def test_status_must_be_identical_or_behind(self):
        for status in ("ahead", "diverged", None):
            forge = Fake(pr=sync_pr())
            forge.cmp = {"status": status, "ahead_by": 0}
            self.assertFalse(bot.pure_sync(forge, sync_pr(), CFG)[0], status)


if __name__ == "__main__":
    unittest.main()
