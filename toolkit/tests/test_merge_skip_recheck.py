"""#481: a landed commit that its group test already proved green is not checked on the base again; any doubt is."""
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO

from botvaerk_forge import ForgeError
from botvaerk_merge import common, tested_merge, watch

from .test_merge_flow import cfg, made
from .test_merge_wait_release import Gh

MAIN_DISPATCH = ("dispatch_workflow", "checks.yml", "main")


def refuse(*_):
    raise ForgeError(500, "boom")


class Base(unittest.TestCase):
    def queue(self, gh, **env):
        err = StringIO()
        with redirect_stdout(StringIO()), redirect_stderr(err):
            rows = tested_merge.run(gh, cfg(**env), False)
        return rows, err.getvalue()

    def watch(self, gh, c=None):
        err = StringIO()
        with redirect_stdout(StringIO()), redirect_stderr(err):
            row = watch.run(gh, c or cfg(), False)
        return row, err.getvalue()

    def frozen(self, gh):
        with redirect_stderr(StringIO()):
            return watch.freeze(gh, cfg(), strict=True)

    def landed(self, alter=None, prs=(3,), **env):
        """A queue run that lands; `alter(gh, sha, run, job)` changes the test result right before the ref update."""
        gh = Gh(prs=prs, hang=False)
        move = gh.move_branch

        def move_branch(branch, sha, force=False):
            if alter:
                alter(gh, sha, *gh.runs[sha][0])
            return move(branch, sha, force)
        gh.move_branch = move_branch
        rows, err = self.queue(gh, **env)
        return gh, rows, err


class SkipTest(Base):
    def test_ac1_a_proven_landing_is_not_checked_again(self):
        gh, rows, err = self.landed()
        self.assertEqual([r["decision"] for r in rows], ["merged"])
        self.assertNotIn(MAIN_DISPATCH, gh.writes)
        self.assertIn(f"not dispatching the checks again on main at {gh.branches['main']}", err)
        before = list(gh.writes)
        row, err = self.watch(gh)
        self.assertEqual((row["decision"], row["reasons"], gh.writes), ("ok", [], before))
        self.assertIn("main-test/3", err)
        self.assertIsNone(self.frozen(gh))

    def test_ac1_the_queue_goes_on_to_the_next_pr_without_checks_on_base(self):
        for wait in ("hold", "release"):
            gh = Gh(prs=(3, 5), hang=False)
            for _ in range(3):
                self.queue(gh, wait=wait)
            self.assertEqual(len(made(gh, "move_branch")), 2, wait)
            self.assertNotIn(MAIN_DISPATCH, gh.writes)

    def test_ac1_a_group_and_a_finished_re_run_count(self):
        def rerun(gh, sha, run, job):
            run.update(run_attempt=2)
        for gh, _, _ in (self.landed(prs=(3, 5), group_size=2), self.landed(alter=rerun)):
            self.assertNotIn(MAIN_DISPATCH, gh.writes)

    def test_ac1_a_first_attempt_still_running_other_jobs_counts(self):
        gh, _, _ = self.landed(alter=lambda gh, sha, run, job: run.update(status="in_progress", conclusion=None))
        self.assertNotIn(MAIN_DISPATCH, gh.writes)


class FailClosedTest(Base):
    def assert_checked(self, alter, why, watch_decision="dispatch"):
        """The queue dispatches the checks on base; so does the watch when the queue's run is not there."""
        gh, _, err = self.landed(alter=alter)
        self.assertIn(MAIN_DISPATCH, gh.writes)
        self.assertIn("not skipping the checks on main", err)
        self.assertIn(why, err)
        gh.runs[gh.branches["main"]] = [p for p in gh.runs[gh.branches["main"]] if p[0]["head_branch"] != "main"]
        row, _ = self.watch(gh)
        self.assertEqual(row["decision"], watch_decision)
        return gh

    def test_ac2_a_tested_check_that_did_not_succeed(self):
        for conclusion in ("failure", "neutral", "skipped", "cancelled"):
            with self.subTest(conclusion):
                self.assert_checked(lambda gh, sha, run, job: job.update(conclusion=conclusion), "concluded")
        self.assert_checked(lambda gh, sha, run, job: job.update(status="in_progress", conclusion=None), "is still")

    def test_ac2_a_tested_check_that_is_missing(self):
        self.assert_checked(lambda gh, sha, run, job: job.update(name="other"), "never reported")

    def test_ac2_a_re_run_in_progress(self):
        self.assert_checked(lambda gh, sha, run, job: run.update(run_attempt=2, status="queued", conclusion=None),
                            "being re-run")

    def test_ac2_two_runs_of_one_workflow(self):
        self.assert_checked(lambda gh, sha, run, job: gh.add_run(sha, run["head_branch"], True), "exactly one test run")

    def test_ac2_two_test_branches_or_a_branch_of_other_prs(self):
        self.assert_checked(lambda gh, sha, run, job: gh.add_run(sha, "main-test/3.t9", True), "one test branch")
        self.assert_checked(lambda gh, sha, run, job: run.update(head_branch="main-test/4"), "one test branch")
        self.assert_checked(lambda gh, sha, run, job: run.update(head_branch="main-test/old"), "one test branch")

    def test_ac2_a_check_workflow_without_a_test_run(self):
        gh, _, _ = self.landed()
        with redirect_stderr(StringIO()):
            _, verdict, why = common.tested_proof(gh, cfg(check_workflows="checks.yml,security.yml"))
        self.assertEqual(verdict, common.UNPROVEN, why)

    def test_ac2_no_run_of_the_bot_on_the_exact_commit(self):
        def other_sha(gh, sha, run, job):
            run.update(head_sha=sha[:-1])

        def by_a_person(gh, sha, run, job):
            run.update(actor={"login": "someone"}, triggering_actor={"login": "someone"})

        def not_dispatched(gh, sha, run, job):
            run.update(event="pull_request")
        for alter in (other_sha, by_a_person, not_dispatched):
            with self.subTest(alter.__name__):   # nothing says it was tested: the watch leaves it to the queue, as before
                self.assert_checked(alter, "no test run", watch_decision="wait")

    def test_ac2_an_api_error(self):
        for method in ("check_runs", "run_jobs", "get_commit"):
            with self.subTest(method):
                gh, _, _ = self.landed()
                setattr(gh, method, refuse)
                with redirect_stderr(StringIO()):
                    _, verdict, why = common.tested_proof(gh, cfg())
                self.assertEqual(verdict, common.UNKNOWN)
                self.assertIn("failed", why)

        def broken(gh, sha, run, job):
            gh.run_jobs = refuse
        gh, _, err = self.landed(alter=broken)
        self.assertIn(MAIN_DISPATCH, gh.writes)
        self.assertIn("reading the test results failed", err)

    def test_ac2_a_head_that_is_not_a_queue_landing(self):
        gh, _, _ = self.landed()
        head = gh.branches["main"]
        gh.commits[head]["commit"]["message"] = "Merge pull request #3 from o/claude/feat-3-x"   # no group trailer
        with redirect_stderr(StringIO()):
            self.assertEqual(common.tested_proof(gh, cfg())[1], common.UNKNOWN)
        gh.commits[head] = {"commit": {"message": "x\n\nMerge-group: 3"}, "parents": []}
        with redirect_stderr(StringIO()):
            self.assertEqual(common.tested_proof(gh, cfg())[1], common.UNKNOWN)

    def test_ac2_nothing_configured_to_prove(self):
        gh, _, _ = self.landed()
        for key in ("tested_checks", "check_workflows"):
            self.assertEqual(common.tested_proof(gh, {**cfg(), key: []})[1], common.UNKNOWN, key)

    def test_ac2_a_proof_of_another_head_does_not_count(self):
        gh, _, _ = self.landed()
        real, reads = gh.branch_sha, []

        def branch_sha(branch):   # the first read gives an older head, later ones the proven one
            reads.append(branch)
            return "older" if branch == "main" and len(reads) == 1 else real(branch)
        gh.branch_sha = branch_sha
        self.assertEqual(self.watch(gh)[0]["decision"], "wait")
        reads.clear()
        self.assertIsNotNone(self.frozen(gh))

    def test_ac2_an_unproven_head_stays_frozen_for_a_strict_read(self):
        gh, _, _ = self.landed()
        gh.runs[gh.branches["main"]][0][1]["conclusion"] = "failure"
        self.assertIsNotNone(self.frozen(gh))


class RedPathTest(Base):
    def test_ac3_check_runs_on_base_are_judged_as_before(self):
        gh, _, _ = self.landed()
        gh.add_run(gh.branches["main"], "main", False)
        before = len(gh.writes)
        row, _ = self.watch(gh)
        self.assertEqual(row["decision"], "rerun")
        self.assertEqual([w[0] for w in gh.writes[before:]], ["rerun_failed_jobs"])
        self.assertIsNotNone(self.frozen(gh))


if __name__ == "__main__":
    unittest.main()
