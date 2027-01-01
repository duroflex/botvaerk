"""scripts/check_own_checks.py: every engine check runs here or is listed as not fitting."""
import contextlib
import io
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import check_own_checks as own  # noqa: E402


class Pr:
    def __init__(self, cid, events=("pr",)):
        self.id, self.events = cid, frozenset(events)


CALL = ("on: pull_request\njobs:\n  a:\n    uses: ./.github/workflows/reusable-toolkit-pr.yml\n")
CHECKS = [Pr("build.a"), Pr("any.weekly", ("weekly",))]


def step(run, extra=""):
    return f"on: pull_request\njobs:\n  a:\n    runs-on: x\n    steps:\n      - run: {run}\n{extra}"


ONLY = step("python3 -m botvaerk_checks run --only any.weekly")


class Problems(unittest.TestCase):
    def test_wired_by_the_reusable_workflow_or_named_with_only(self):
        self.assertEqual(own.problems(CHECKS, {}, {"pr.yml": CALL, "w.yml": ONLY}), [])

    def test_names_every_check_that_neither_runs_nor_is_listed(self):
        found = own.problems(CHECKS, {}, {})
        self.assertEqual([f.split()[0] for f in found], ["build.a", "any.weekly"])
        self.assertEqual(own.problems(CHECKS, {"build.a": "x", "any.weekly": "y"}, {}), [])

    def test_unknown_id_and_listed_id_that_runs(self):
        found = own.problems(CHECKS, {"build.gone": "x", "any.weekly": "y"}, {"pr.yml": CALL, "w.yml": ONLY})
        self.assertEqual(found, ["does_not_fit lists build.gone, which is no check",
                                 "does_not_fit lists any.weekly, but a workflow runs it with --only"])

    def test_a_reusable_workflow_counts_only_when_called_here(self):
        files = {"reusable-x.yml": ONLY}
        self.assertEqual(len(own.problems(CHECKS[1:], {}, files)), 1)
        files["c.yml"] = "on: push\njobs:\n  a:\n    uses: ./.github/workflows/reusable-x.yml\n"
        self.assertEqual(own.problems(CHECKS[1:], {}, files), [])

    def test_a_step_that_cannot_block_does_not_count(self):
        soft = step("python3 -m botvaerk_checks run --only any.weekly", "        continue-on-error: true\n")
        self.assertEqual(len(own.problems(CHECKS[1:], {}, {"w.yml": soft})), 1)


class ThisRepo(unittest.TestCase):
    def test_botvaerk_passes(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = own.main([])
        self.assertEqual(code, 0, out.getvalue())


if __name__ == "__main__":
    unittest.main()
