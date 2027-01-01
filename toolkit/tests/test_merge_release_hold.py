"""Releases go first (#489): no group and no write to base while a run of a `release_workflows` file is not finished."""
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import timedelta
from io import StringIO

from botvaerk_merge import common, tested_merge, watch

from .test_merge_flow import ENV, REPO, FakeGh, cfg, made
from .test_merge_wait_release import START, Gh
from .test_merge_workflow import caller_if, evaluates, read

MARKER = "merge-bot/release-waiting/main"
WAKE = ("dispatch_workflow", "merge-bot.yml", "main")
HELD = "release run 900 of release.yml is in progress"


def release(status="in_progress", minutes=5, name="release.yml", rid=900, repo=REPO, event="schedule"):
    stamp = (START - timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")
    return {"id": rid, "status": status, "path": f".github/workflows/{name}", "event": event,
            "run_started_at": stamp, "head_repository": {"full_name": repo}}


class Releases:
    """Mixin of the fake forges: the runs `list_runs` answers with."""
    releases = ()

    def list_runs(self, status):
        return [r for r in self.releases if r["status"] == status]


class HoldGh(Releases, FakeGh):
    pass


class WaitGh(Releases, Gh):
    pass


def config(**env):
    c = cfg(**{"release_workflows": "release.yml", **env})
    c["now"] = lambda: START
    c["workflow_ref"] = f"{REPO}/.github/workflows/merge-bot.yml@refs/heads/main"
    return c


def queue(gh, dry_run=False, **env):
    err = StringIO()
    with redirect_stdout(StringIO()), redirect_stderr(err):
        rows = tested_merge.run(gh, config(**env), dry_run)
    return rows, err.getvalue()


def run_watch(gh, **env):
    out, err = StringIO(), StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = watch.main(gh, config(**env), False)
    return code, out.getvalue() + err.getvalue()


def writes(gh, *kinds):
    return [w for kind in kinds for w in made(gh, kind)]


class QueueHoldTest(unittest.TestCase):
    def assert_held(self, run, **env):
        gh = HoldGh(prs=(3,))
        gh.releases = [run]
        rows, log = queue(gh, **env)
        self.assertEqual(rows, [{"decision": "wait", "reasons": [HELD]}])
        self.assertEqual(writes(gh, "merge_branch", "move_branch", "dispatch_workflow"), [])
        self.assertFalse([b for b in gh.branches if b.startswith("main-test/")])
        self.assertIn(MARKER, gh.branches)
        self.assertEqual(gh.prs[3]["labels"], [{"name": "merge:ready"}])
        return log

    def test_every_unfinished_state_holds_both_modes(self):
        for status in ("requested", "pending", "waiting", "queued", "in_progress"):
            for mode in ("hold", "release"):
                with self.subTest(status=status, mode=mode):
                    self.assert_held(release(status), wait=mode)

    def test_any_event_holds(self):
        for event in ("schedule", "workflow_dispatch", "push"):
            self.assert_held(release(event=event))

    def assert_lands(self, runs, **env):
        gh = HoldGh(prs=(3,))
        gh.releases = runs
        rows, log = queue(gh, **env)
        self.assertEqual([r["decision"] for r in rows], ["merged"])
        self.assertNotIn(MARKER, gh.branches)
        return log

    def test_finished_other_and_foreign_runs_do_not_hold(self):
        log = self.assert_lands([release("completed"), release(name="nightly.yml"), release(repo="someone/fork")])
        self.assertNotIn("::warning::", log)

    def test_feature_off_reads_no_run_list(self):
        gh = HoldGh(prs=(3,))
        gh.list_runs = lambda status: self.fail("off reads nothing")
        rows, _ = queue(gh, release_workflows="")
        self.assertEqual([r["decision"] for r in rows], ["merged"])

    def test_a_stale_run_is_ignored_loudly(self):
        log = self.assert_lands([release(minutes=361)])
        self.assertIn("::warning::release run 900 of release.yml is older than 360 minutes", log)
        self.assert_held(release(minutes=359))
        self.assert_held(release(minutes=361), release_wait_max_minutes="400")

    def test_a_run_with_no_readable_start_holds(self):
        self.assert_held({**release(), "run_started_at": None})

    def test_a_second_listed_workflow_holds(self):
        self.assert_held(release(), release_workflows="deploy.yml, release.yml")

    def test_the_repair_pr_is_held_too_and_the_log_says_so(self):
        gh = HoldGh(prs=(3,))
        gh.releases = [release()]
        gh.prs[3]["labels"].append({"name": "merge:unblock"})
        gh.add_run("base0", "main", False, attempt=2)   # red and not revertible: only the repair may land
        rows, log = queue(gh)
        self.assertEqual(rows[-1], {"decision": "wait", "reasons": [HELD]})
        self.assertEqual(writes(gh, "move_branch"), [])
        self.assertIn("also no merge:unblock repair", log)

    def test_a_dry_run_reports_and_writes_nothing(self):
        gh = HoldGh(prs=(3,))
        gh.releases = [release()]
        rows, _ = queue(gh, dry_run=True)
        self.assertEqual(rows, [{"decision": "wait", "reasons": [HELD]}])
        self.assertEqual((gh.writes, gh.markers), ([], []))

    def test_a_release_that_starts_during_the_test_stops_the_landing(self):
        gh = HoldGh(prs=(3,))
        real = gh.dispatch_workflow

        def dispatch_workflow(workflow, ref, inputs=None):
            real(workflow, ref, inputs)
            gh.releases = [release()]
        gh.dispatch_workflow = dispatch_workflow
        rows, _ = queue(gh)
        self.assertEqual(rows, [{"decision": "wait", "reasons": [HELD]}])
        self.assertEqual(writes(gh, "move_branch"), [])
        self.assertEqual(gh.branches["main"], "base0")

    def test_a_release_that_starts_after_a_landing_stops_the_next_group(self):
        gh = HoldGh(prs=(3, 5))
        real = gh.move_branch

        def move_branch(branch, sha, force=False):
            real(branch, sha, force)
            gh.releases = [release()]
        gh.move_branch = move_branch
        rows, _ = queue(gh)
        self.assertEqual([r["decision"] for r in rows], ["merged", "wait"])
        self.assertEqual(rows[-1]["reasons"], [HELD])
        self.assertEqual(len(writes(gh, "merge_branch")), 1)


class WaitReleaseHoldTest(unittest.TestCase):
    """`wait: release`: the tested branch stays during the release and lands after it."""

    def test_a_green_branch_stays_and_lands_after_the_release(self):
        gh = WaitGh(prs=(3,))
        queue(gh, wait="release")
        branch, = [b for b in gh.branches if b.startswith("main-test/")]
        tip = gh.branches[branch]
        gh.finish()
        gh.releases = [release()]
        rows, _ = queue(gh, wait="release")
        self.assertEqual(rows, [{"decision": "wait", "reasons": [HELD]}])
        self.assertEqual((writes(gh, "move_branch"), gh.branches[branch]), ([], tip))
        gh.releases = [release("completed")]
        rows, _ = queue(gh, wait="release")
        self.assertEqual(rows[0]["decision"], "merged")
        self.assertEqual(writes(gh, "move_branch"), [("move_branch", "main", tip, False)])

    def test_a_release_that_starts_right_before_the_landing_keeps_the_branch(self):
        gh = WaitGh(prs=(3,))
        queue(gh, wait="release")
        branch, = [b for b in gh.branches if b.startswith("main-test/")]
        gh.finish()
        answers = iter([[]] * 5)   # the first read (five states) sees nothing
        gh.list_runs = lambda status: next(answers, [release()] if status == "in_progress" else [])
        rows, _ = queue(gh, wait="release")
        self.assertEqual(rows[-1], {"decision": "wait", "reasons": [HELD]})
        self.assertEqual(writes(gh, "move_branch"), [])
        self.assertIn(branch, gh.branches)

    def test_a_release_that_starts_during_the_run_stops_a_new_group(self):
        gh = WaitGh(prs=(3,))
        answers = iter([[]] * 5)
        gh.list_runs = lambda status: next(answers, [release()] if status == "in_progress" else [])
        rows, _ = queue(gh, wait="release")
        self.assertEqual(rows, [{"decision": "wait", "reasons": [HELD]}])
        self.assertEqual(writes(gh, "merge_branch"), [])


class WatchTest(unittest.TestCase):
    def red(self):
        gh = HoldGh(prs=(3,))
        queue(gh, release_workflows="")   # lands #3, so the head of main is a merge the watch can revert
        head = gh.branches["main"]
        gh.commits[head] = {"commit": {"message": "Merge pull request #3 from o/x\n\nMerge-group: 3", "tree": {"sha": "t"}},
                            "parents": [{"sha": "base0"}, {"sha": "h3"}]}
        gh.commits["base0"] = {"commit": {"message": "x", "tree": {"sha": "t0"}}, "parents": []}
        gh.runs[head] = []
        gh.add_run(head, "main", False, attempt=2)
        del gh.writes[:]
        return gh, head

    def test_the_revert_waits_for_the_release(self):
        gh, head = self.red()
        gh.releases = [release()]
        code, log = run_watch(gh)
        self.assertEqual(code, 0)
        self.assertEqual(writes(gh, "create_commit", "move_branch", "add_labels"), [])
        self.assertIn('"decision": "wait"', log)
        self.assertIn(HELD, log)
        self.assertIn("NOT reverted", log)
        gh.releases = []
        run_watch(gh)
        self.assertEqual(writes(gh, "move_branch"), [("move_branch", "main", "revert1", False)])

    def test_the_watch_wakes_a_held_queue_only_after_the_release(self):
        gh = HoldGh(prs=(3,))
        gh.releases = [release()]
        queue(gh)
        for _ in range(2):
            run_watch(gh)
        self.assertNotIn(WAKE, gh.writes)
        self.assertIn(MARKER, gh.branches)
        gh.releases = []
        run_watch(gh)
        run_watch(gh)
        self.assertEqual(gh.writes.count(WAKE), 1)
        self.assertNotIn(MARKER, gh.branches)

    def test_a_watch_without_the_input_never_wakes_a_held_queue(self):
        gh = HoldGh(prs=(3,))
        gh.releases = [release()]
        queue(gh)
        run_watch(gh, release_workflows="")
        self.assertNotIn(WAKE, gh.writes)


class ConfigAndWiringTest(unittest.TestCase):
    def test_defaults_and_bad_values(self):
        c = common.load_cfg(ENV)
        self.assertEqual((c["release_workflows"], c["release_wait_max_minutes"]), ([], 360))
        ref = {"GITHUB_WORKFLOW_REF": f"{REPO}/.github/workflows/merge-bot.yml@refs/heads/main"}
        for key, value in (("INPUT_RELEASE_WORKFLOWS", "../x.yml"), ("INPUT_RELEASE_WORKFLOWS", "release"),
                           ("INPUT_RELEASE_WORKFLOWS", "merge-bot.yml"), ("INPUT_RELEASE_WAIT_MAX_MINUTES", "0"),
                           ("INPUT_RELEASE_WAIT_MAX_MINUTES", "soon")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                common.load_cfg({**ENV, **ref, key: value})

    def test_the_reusable_passes_both_inputs_and_may_read_runs(self):
        text = read(".github", "workflows", "reusable-merge-bot.yml")
        for name in ("release_workflows", "release_wait_max_minutes"):
            self.assertIn(f"INPUT_{name.upper()}: ${{{{ inputs.{name} }}}}", text)
        self.assertIn('default: "360"', text)
        self.assertRegex(text, r"\n      actions: write ")

    def test_our_caller_holds_both_jobs_and_wakes_after_a_cut(self):
        caller = read(".github", "workflows", "merge-bot.yml")
        self.assertEqual(caller.count("release_workflows: release-cut.yml"), 2)
        name = read(".github", "workflows", "release-cut.yml").split('\nname: "', 1)[1].split('"', 1)[0]
        self.assertIn(f'"{name}"]', caller)
        cut = ".github/workflows/release-cut.yml"
        self.assertTrue(evaluates(caller_if("queue"), "workflow_run", "main", cut))
        self.assertFalse(evaluates(caller_if("queue"), "workflow_run", "main", ".github/workflows/merge-gate.yml"))
        self.assertTrue(evaluates(caller_if("watch"), "workflow_run", "main", cut))


if __name__ == "__main__":
    unittest.main()
