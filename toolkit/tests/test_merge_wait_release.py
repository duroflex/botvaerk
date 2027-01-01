"""`wait: release` (#465): the queue ends after the dispatch; later runs judge the test branch they find."""
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO

from botvaerk_forge import ForgeError
from botvaerk_merge import common, tested_merge

from .test_merge_flow import ENV, FakeGh, cfg, made

START = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


class Gh(FakeGh):
    """FakeGh whose merges are real commits (parents, message, tree = the set of PRs in it). `hang` keeps dispatched
    runs running until `finish()`."""

    def __init__(self, *a, hang=True, **k):
        super().__init__(*a, **k)
        self.hang, self.deleted = hang, []

    def merge_branch(self, base, head, message):
        first = self.branches[base]
        made_ = super().merge_branch(base, head, message)
        tip = made_["sha"]
        tree = "tree-" + "-".join(str(n) for n in sorted(self.contains[tip]))
        self.commits[tip] = {"commit": {"message": message, "tree": {"sha": tree}},
                             "parents": [{"sha": first}, {"sha": head}]}
        self.tipbase[tip] = self.origin[base] = self.origin.get(base, first)
        return made_

    def delete_branch(self, name):
        if name not in self.branches:
            raise ForgeError(422, "Reference does not exist")
        self.deleted.append(name)
        super().delete_branch(name)

    def dispatch_workflow(self, workflow, ref, inputs=None):
        super().dispatch_workflow(workflow, ref, inputs)
        if self.hang and ref != "main" and workflow != "merge-bot.yml":
            run, job = self.runs[self.branches[ref]][-1]
            run.update(status="in_progress", conclusion=None)
            job.update(status="in_progress", conclusion=None)

    def finish(self, conclusion=None):
        """End every hanging run: red when its commit holds a bad PR (or as told)."""
        for sha, runs in self.runs.items():
            for run, job in runs:
                if run["status"] != "completed":
                    result = conclusion or ("failure" if self.contains.get(sha, set()) & self.bad else "success")
                    run.update(status="completed", conclusion=result)
                    job.update(status="completed", conclusion=result)


class Base(unittest.TestCase):
    prs, bad, size = (3, 5, 8), (), 1

    def setUp(self):
        self.gh = Gh(prs=self.prs, bad=self.bad)
        self.minutes = 0

    def run_queue(self, **env):
        c = cfg(**{"wait": "release", "group_size": self.size, **env})
        c["now"] = lambda: START + timedelta(minutes=self.minutes)
        c["sleep"] = lambda s: self.fail("a release run never waits") if s > 5 else None
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            return tested_merge.run(self.gh, c, False)

    def branches(self):
        return sorted(n for n in self.gh.branches if n.startswith("main-test/"))

    def landed(self):
        return made(self.gh, "move_branch")

    def main_checks_done(self):
        self.gh.finish()

    def dispatched(self):
        return [w[2] for w in made(self.gh, "dispatch_workflow") if w[2] != "main"]


class ReleaseTest(Base):
    def test_the_first_run_dispatches_and_ends_and_the_next_one_lands_the_tested_commit(self):
        self.assertEqual([r["decision"] for r in self.run_queue()], ["wait"])
        name, = self.branches()
        self.assertRegex(name, r"^main-test/3\.t\d+$")
        tip = self.gh.branches[name]
        self.assertEqual(self.landed(), [])
        self.gh.finish()
        rows = self.run_queue()
        self.assertEqual([(r.get("pr"), r["decision"]) for r in rows][0], (3, "merged"))
        self.assertEqual(self.landed(), [("move_branch", "main", tip, False)])
        self.assertNotIn(name, self.gh.branches)
        self.assertEqual([b for b in self.gh.branches if b.startswith("merge-bot/scratch/")], [])

    def test_a_wake_while_checks_run_changes_nothing_and_starts_no_second_test(self):
        self.run_queue()
        before, tests = list(self.gh.writes), self.branches()
        for _ in range(2):
            self.assertEqual([r["decision"] for r in self.run_queue()], ["wait"])
        self.assertEqual((self.gh.writes, self.branches()), (before, tests))

    def test_a_double_wake_after_green_lands_once_and_waits_for_the_checks_on_main(self):
        self.run_queue()
        self.gh.finish()
        real, move = self.gh.dispatch_workflow, self.gh.move_branch

        def move_branch(branch, sha, force=False):   # a second test branch of the commit: the landing is not proven (#481)
            self.gh.add_run(sha, "main-test/3.t1", True)
            return move(branch, sha, force)
        self.gh.move_branch = move_branch

        def dispatch_workflow(workflow, ref, inputs=None):   # the checks on main stay running
            real(workflow, ref, inputs)
            if ref == "main":
                run, job = self.gh.runs[self.gh.branches["main"]][-1]
                run.update(status="queued", conclusion=None)
                job.update(status="queued", conclusion=None)
        self.gh.dispatch_workflow = dispatch_workflow
        self.assertEqual([r["decision"] for r in self.run_queue()], ["merged", "wait"])
        self.assertEqual([r["decision"] for r in self.run_queue()], ["wait"])
        self.assertEqual((len(self.landed()), self.branches()), (1, []))
        self.assertIn("merge-bot/queue-waiting/main", self.gh.branches)   # the watch wakes the queue

    def test_after_a_landing_with_free_base_the_next_pr_is_started(self):
        self.gh.hang = False
        self.run_queue()
        self.run_queue()
        self.assertEqual(len(self.landed()), 1)
        self.assertRegex(self.branches()[0], r"^main-test/5\.t")

    def test_a_second_run_that_lands_the_same_branch_at_once_does_no_harm(self):
        self.run_queue()
        self.gh.finish()
        name, = self.branches()
        real, again = self.gh.move_branch, []

        def move_branch(branch, sha, force=False):
            if not again:
                again.append(1)
                self.gh.hang = True
                self.run_queue()   # the other run, between this run's checks and its ref update
            real(branch, sha, force)
        self.gh.move_branch = move_branch
        rows = self.run_queue()
        self.assertNotIn("error", [r["decision"] for r in rows])
        self.assertIn(3, self.gh.contains["main"])
        self.assertNotIn(name, self.gh.branches)
        self.assertLessEqual(len(self.branches()), 1)

    def test_a_run_during_a_dispatch_does_not_start_a_second_test(self):
        real, rows = self.gh.dispatch_workflow, []

        def dispatch_workflow(workflow, ref, inputs=None):
            if ref != "main" and not rows:
                rows.append(None)
                rows.extend(self.run_queue())
            real(workflow, ref, inputs)
        self.gh.dispatch_workflow = dispatch_workflow
        self.run_queue()
        self.assertEqual((len(self.branches()), len(self.dispatched())), (1, 1))

    def test_base_moved_drops_the_branch_and_rebuilds(self):
        self.run_queue()
        old, = self.branches()
        self.gh.finish()
        self.gh.branches["main"] = "person1"
        self.gh.contains["person1"] = set()
        self.minutes = 1
        self.run_queue()
        new, = self.branches()
        self.assertNotEqual(old, new)
        self.assertEqual(self.landed(), [])
        self.assertEqual(self.gh.tipbase[self.gh.branches[new]], "person1")

    def test_base_moving_during_the_landing_lands_nothing_and_rebuilds_later(self):
        self.run_queue()
        self.gh.finish()
        real = self.gh.move_branch

        def move_branch(branch, sha, force=False):
            self.gh.branches["main"], self.gh.contains["person1"] = "person1", set()
            self.gh.move_branch = real
            real(branch, sha, force)
        self.gh.move_branch = move_branch
        self.minutes = 1
        self.assertNotIn("merged", [r["decision"] for r in self.run_queue()])
        self.assertEqual(self.gh.branches["main"], "person1")
        self.assertEqual(self.branches(), [])   # unchecked head of a person: frozen, the watch checks it first
        self.assertIn("merge-bot/queue-waiting/main", self.gh.branches)

    def test_the_repair_pr_goes_before_the_test_in_flight_when_base_cannot_be_reverted(self):
        self.run_queue()
        self.gh.prs[5]["labels"].append({"name": "merge:unblock"})
        self.gh.add_run("base0", "main", False, attempt=2)   # red, and base0 is no merge commit: not revertible
        self.run_queue()
        self.assertRegex(self.branches()[0], r"^main-test/5\.t")
        self.assertEqual(len(self.branches()), 1)

    def test_a_new_head_on_the_pr_drops_the_branch_even_when_green(self):
        self.run_queue()
        self.gh.finish()
        self.gh.prs[3]["head"] = {**self.gh.prs[3]["head"], "sha": "h03"}
        self.minutes = 1
        self.run_queue()
        self.assertEqual(self.landed(), [])
        self.assertEqual(self.gh.commits[self.gh.branches[self.branches()[0]]]["parents"][1]["sha"], "h03")

    def assert_refused_branch(self, alter):
        self.run_queue()
        self.gh.finish()
        name, = self.branches()
        tip = self.gh.branches[name]
        alter(name, tip)
        self.minutes = 1
        self.run_queue()
        self.assertEqual(self.landed(), [])
        self.assertIn(name, self.gh.deleted)
        self.assertEqual(self.gh.branches["main"], "base0")
        self.assertEqual(len(self.branches()), 1)   # rebuilt

    def test_an_extra_commit_on_the_branch_is_refused(self):
        def alter(name, tip):
            self.gh.commits["evil"] = {"commit": {"message": "x", "tree": {"sha": "t"}}, "parents": [{"sha": tip}]}
            self.gh.branches[name] = "evil"
        self.assert_refused_branch(alter)

    def test_a_merge_with_a_changed_tree_is_refused_although_it_looks_right(self):
        def alter(name, tip):   # same parents and message, other content, and green bot runs on it
            self.gh.commits["forged"] = {**self.gh.commits[tip], "commit": {**self.gh.commits[tip]["commit"],
                                                                          "tree": {"sha": "evil-tree"}}}
            self.gh.branches[name], self.gh.contains["forged"] = "forged", {3}
            self.gh.add_run("forged", name, True)
        self.assert_refused_branch(alter)

    def test_a_changed_message_is_refused(self):
        def alter(name, tip):
            self.gh.commits[tip]["commit"]["message"] += "\n\nCloses #1"
        self.assert_refused_branch(alter)

    def test_a_made_up_branch_neither_lands_nor_replaces_the_test_in_flight(self):
        self.run_queue()
        name, = self.branches()
        self.gh.branches["main-test/3.t1"] = "nothing"
        self.gh.branches["main-test/junk"] = "base0"
        self.gh.branches["main-test/5.t99999999999"] = "base0"
        self.run_queue()
        self.assertEqual(self.branches(), [name])
        self.assertEqual(len(self.dispatched()), 1)

    def test_a_pr_that_lost_its_label_frees_the_queue(self):
        self.run_queue()
        self.gh.prs[3]["labels"] = []
        self.minutes = 1
        self.run_queue()
        self.assertRegex(self.branches()[0], r"^main-test/5\.t")
        self.assertEqual(len(self.branches()), 1)

    def test_a_cancelled_check_run_does_not_strand_the_queue(self):
        self.run_queue()
        self.gh.finish("cancelled")
        self.assertEqual(self.run_queue()[0]["decision"], "refuse")
        self.assertEqual(self.gh.prs[3]["labels"], [])
        self.assertRegex(self.branches()[0], r"^main-test/5\.t")

    def test_a_single_red_pr_is_refused_once(self):
        self.gh.bad = {3}
        self.run_queue()
        self.gh.finish()
        self.run_queue()
        self.run_queue()
        self.assertEqual(len([w for w in made(self.gh, "add_comment") if w[1] == 3]), 1)
        self.assertEqual(self.landed(), [])

    def test_timeout_refuses_and_moves_on(self):
        self.run_queue()
        self.minutes = 45
        self.assertEqual(self.run_queue()[0]["decision"], "wait")
        self.minutes = 46
        rows = self.run_queue()
        self.assertEqual(rows[0]["decision"], "refuse")
        self.assertIn("within 45 minutes", rows[0]["reasons"][0])
        self.assertRegex(self.branches()[0], r"^main-test/5\.t")

    def test_green_checks_are_landed_however_late_the_run_comes(self):
        self.run_queue()
        self.gh.finish()
        self.minutes = 600
        self.assertEqual(self.run_queue()[0]["decision"], "merged")

    def test_a_branch_without_runs_gets_its_checks_dispatched_once_after_a_grace_time(self):
        self.run_queue()
        name, = self.branches()
        self.gh.runs[self.gh.branches[name]] = []
        self.minutes = 4
        self.run_queue()
        self.assertEqual(len(self.dispatched()), 1)
        self.minutes = 6
        self.run_queue()
        self.run_queue()
        self.assertEqual(self.dispatched(), [name, name])
        self.gh.finish()
        self.assertEqual(self.run_queue()[0]["decision"], "merged")

    def kill_before_dispatch(self, **env):
        real = self.gh.dispatch_workflow

        def killed(*a, **k):
            raise KeyboardInterrupt   # not an Exception: like a killed run, no cleanup
        self.gh.dispatch_workflow = killed
        with self.assertRaises(KeyboardInterrupt):
            self.run_queue(**env)
        self.gh.dispatch_workflow = real

    def test_a_late_run_builds_a_never_checked_branch_again_instead_of_refusing(self):
        self.kill_before_dispatch()
        old, = self.branches()
        self.minutes = 100
        self.assertEqual([r["decision"] for r in self.run_queue()], ["wait"])
        new, = self.branches()
        self.assertNotEqual(old, new)
        self.assertTrue(new.startswith("main-test/3.t") and new.endswith(".again"))
        self.assertEqual((self.dispatched(), self.gh.prs[3]["labels"]), ([new], [{"name": "merge:ready"}]))
        self.gh.finish()
        self.assertEqual(self.run_queue()[0]["decision"], "merged")

    def test_checks_that_never_show_up_are_rebuilt_once_and_then_refused(self):
        real = self.gh.dispatch_workflow

        def dispatch_workflow(workflow, ref, inputs=None):   # accepted, but no run is ever listed
            real(workflow, ref, inputs)
            self.gh.runs.pop(self.gh.branches[ref], None)
        self.gh.dispatch_workflow = dispatch_workflow
        self.run_queue()
        self.minutes = 46
        self.assertEqual([r["decision"] for r in self.run_queue()], ["wait"])
        self.minutes = 92
        rows = self.run_queue()
        self.assertEqual(rows[0]["decision"], "refuse")
        self.assertIn("no check run started", rows[0]["reasons"][0])
        self.assertRegex(self.branches()[0], r"^main-test/5\.t\d+$")

    def test_a_dispatch_that_keeps_failing_fails_each_run_and_refuses_nothing(self):
        self.kill_before_dispatch()
        self.gh.fail["dispatch_workflow"] = 500
        for self.minutes in (100, 200, 300):
            with self.assertRaises(ForgeError):
                self.run_queue()
            self.assertEqual(self.branches(), [])
        self.assertEqual(self.gh.prs[3]["labels"], [{"name": "merge:ready"}])
        self.assertEqual(made(self.gh, "add_comment"), [])

    def test_checks_dispatched_late_get_their_full_time(self):
        self.kill_before_dispatch()
        self.minutes = 40
        self.run_queue()
        name, = self.branches()
        for run, job in self.gh.runs[self.gh.branches[name]]:
            run.update(created_at=(START + timedelta(minutes=40)).isoformat())
        self.minutes = 80
        self.assertEqual(self.run_queue()[0]["decision"], "wait")
        self.minutes = 86
        self.assertEqual(self.run_queue()[0]["decision"], "refuse")

    def test_a_scratch_branch_left_by_a_killed_run_is_removed(self):
        self.gh.branches["merge-bot/scratch/main/abc"] = "base0"
        self.run_queue()
        self.assertNotIn("merge-bot/scratch/main/abc", self.gh.branches)

    def hand_built(self, name, *numbers):
        """A test branch with exactly the bot's merges of these PRs, but no run."""
        self.gh.create_branch(name, "base0")
        tested_merge.build(self.gh, cfg(), [self.gh.get_pr(n) for n in numbers], name, "base0")

    def now(self):
        return int(START.timestamp())

    def test_a_branch_out_of_queue_order_or_over_the_group_size_is_dropped(self):
        for numbers, size in (((5, 3), 2), ((3, 5), 1)):
            self.setUp()
            name = f"main-test/{numbers[0]}-{numbers[1]}.t{self.now()}"
            self.hand_built(name, *numbers)
            self.gh.add_run(self.gh.branches[name], name, True)
            self.run_queue(group_size=size)
            self.assertIn(name, self.gh.deleted)
            self.assertEqual(self.landed(), [])

    def test_the_branch_with_bot_runs_is_judged_before_an_older_one_without(self):
        self.run_queue()
        name, = self.branches()
        self.hand_built(f"main-test/3.t{self.now() - 60}", 3)
        self.run_queue()
        self.assertEqual(self.branches(), [name])

    def test_a_branch_that_cannot_be_landed_is_deleted(self):
        self.run_queue()
        self.gh.finish()
        name, = self.branches()
        self.gh.fail["move_branch"] = 403
        with self.assertRaises(ForgeError):
            self.run_queue()
        self.assertNotIn(name, self.gh.branches)

    def test_a_pr_that_adds_nothing_is_not_part_of_a_built_group(self):
        real = self.gh.merge_branch
        self.gh.merge_branch = lambda base, head, message: {} if head == "h5" else real(base, head, message)
        self.run_queue(group_size=3)
        self.assertRegex(self.branches()[0], r"^main-test/3\.t")

    def test_one_green_workflow_of_two_waits_for_the_other(self):
        env = {"check_workflows": "checks.yml,security.yml", "tested_checks": "checks,security"}
        self.gh.hang = False
        self.run_queue(**env)
        runs = self.gh.runs[self.gh.branches[self.branches()[0]]]
        del runs[1]   # the second run is not listed yet
        self.assertEqual(self.run_queue(**env)[0]["decision"], "wait")
        self.assertEqual(self.landed(), [])

    def test_a_frozen_base_keeps_the_test_and_marks_the_queue_for_the_watch(self):
        self.run_queue()
        name, = self.branches()
        self.gh.finish()
        self.gh.add_run("base0", "main", True)
        run, job = self.gh.runs["base0"][-1]
        run.update(status="in_progress", conclusion=None)
        job.update(status="in_progress", conclusion=None)
        self.assertEqual(self.run_queue()[0]["decision"], "wait")
        self.assertEqual((self.landed(), self.branches()), ([], [name]))
        self.assertIn("merge-bot/queue-waiting/main", self.gh.branches)


class ReleaseGroupTest(Base):
    prs, bad, size = (3, 5, 8, 9), (8,), 4

    def test_a_red_group_converges(self):
        seen = []
        for _ in range(12):
            self.run_queue()
            seen += [n.split("/")[1].split(".")[0] for n in self.branches()]
            self.gh.finish()
            self.minutes += 1
            if not self.gh.prs[3]["labels"] and not self.branches():
                break
        for _ in range(8):
            self.run_queue()
            self.gh.finish()
            self.minutes += 1
        self.assertEqual(seen[:2], ["3-5-8-9", "3-5"])
        self.assertEqual({n for n in (3, 5, 8, 9) if n in self.gh.contains["main"]}, {3, 5, 9})
        self.assertEqual(self.gh.prs[8]["labels"], [])
        self.assertEqual(self.branches(), [])

    def test_a_conflict_is_split_at_once(self):
        self.gh.conflict = {3}
        rows = self.run_queue()
        self.assertEqual([r["decision"] for r in rows], ["refuse", "wait"])
        self.assertRegex(self.branches()[0], r"^main-test/5-8-9\.t")


class HoldUnchangedTest(unittest.TestCase):
    def test_hold_is_the_default_and_other_values_are_refused(self):
        self.assertEqual(common.load_cfg(ENV)["wait"], "hold")
        with self.assertRaises(ValueError):
            common.load_cfg({**ENV, "INPUT_WAIT": "later"})

    def test_hold_lands_in_one_run_on_the_plain_branch_name(self):
        gh = FakeGh(prs=(3,))
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            rows = tested_merge.run(gh, cfg(wait="hold"), False)
        self.assertEqual([r["decision"] for r in rows], ["merged"])
        self.assertIn(("create_branch", "main-test/3", "base0"), gh.writes)

    def test_the_workflow_passes_the_input_with_hold_as_default(self):
        from .test_merge_workflow import read
        text = read(".github", "workflows", "reusable-merge-bot.yml")
        self.assertRegex(text, r'(?s)\n      wait:\n.*?default: "hold"')
        self.assertIn("INPUT_WAIT: ${{ inputs.wait }}", text)


if __name__ == "__main__":
    unittest.main()
