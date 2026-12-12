"""Offline tests of the pure decision logic of the `next` flow. Run: python3 -m unittest discover -s toolkit/tests -t toolkit"""
import unittest

from botvaerk_next import plan


def pr(n, created):
    return {"number": n, "created_at": created}


class QueueTest(unittest.TestCase):
    def test_oldest_first_then_by_number(self):
        q = plan.queue_order([pr(9, "2026-01-02"), pr(5, "2026-01-03"), pr(7, "2026-01-02"), pr(3, "2026-01-01")])
        self.assertEqual([p["number"] for p in q], [3, 7, 9, 5])

    def test_group_takes_the_front_and_size_is_at_least_one(self):
        q = [pr(n, "2026-01-0%d" % n) for n in range(1, 6)]
        self.assertEqual([p["number"] for p in plan.take_group(q, 3)], [1, 2, 3])
        self.assertEqual([p["number"] for p in plan.take_group(q, 0)], [1])
        self.assertEqual(len(plan.take_group(q, 99)), 5)
        self.assertEqual(plan.take_group([], 3), [])

    def test_split_halves_until_single(self):
        self.assertEqual(plan.split([1, 2, 3, 4]), [[1, 2], [3, 4]])
        self.assertEqual(plan.split([1, 2, 3]), [[1], [2, 3]])
        self.assertEqual(plan.split([1, 2]), [[1], [2]])
        self.assertEqual(plan.split([1]), [])
        self.assertEqual(plan.split([]), [])


class WatchTest(unittest.TestCase):
    def test_green_and_wait_need_no_action(self):
        self.assertEqual(plan.watch_decision(plan.GREEN, 1, [], set()), "ok")
        self.assertEqual(plan.watch_decision(plan.WAIT, 2, ["t"], set()), "wait")

    def test_first_red_is_rerun_once_even_for_a_known_flake(self):
        self.assertEqual(plan.watch_decision(plan.RED, 1, ["t"], set()), "rerun")
        self.assertEqual(plan.watch_decision(plan.RED, 1, ["t"], {"t"}), "rerun")

    def test_red_after_rerun_reverts(self):
        self.assertEqual(plan.watch_decision(plan.RED, 2, ["t"], set()), "revert")
        self.assertEqual(plan.watch_decision(plan.RED, 2, ["t", "u"], {"t"}), "revert")

    def test_red_after_rerun_with_only_known_flakes_is_not_reverted(self):
        self.assertEqual(plan.watch_decision(plan.RED, 2, ["t", "u"], {"t", "u"}), "flake")

    def test_red_without_a_named_job_reverts(self):
        self.assertEqual(plan.watch_decision(plan.RED, 2, [], {"t"}), "revert")

    def test_flake_file_format(self):
        text = "# known flakes\ne2e / login  # sometimes slow\n\n  unit (py3.12) \n"
        self.assertEqual(plan.parse_flakes(text), {"e2e / login", "unit (py3.12)"})
        self.assertEqual(plan.parse_flakes(""), set())
        self.assertEqual(plan.parse_flakes(None), set())


class RevertTargetTest(unittest.TestCase):
    def commit(self, message, parents=2):
        return {"commit": {"message": message}, "parents": [{"sha": str(i)} for i in range(parents)]}

    def test_a_pull_request_merge_commit_names_its_pr(self):
        self.assertEqual(plan.revert_target(self.commit("Merge pull request #41 from o/claude/feat-1-x\n\nTitle")), (41, ""))

    def test_everything_else_is_not_reverted(self):
        for c in (self.commit("Merge pull request #41 from o/x", parents=1), self.commit("Fix things"),
                  self.commit('Revert "Merge pull request #41 from o/x"'), {}):
            number, why = plan.revert_target(c)
            self.assertIsNone(number)
            self.assertTrue(why)


class SyncDecisionTest(unittest.TestCase):
    def test_main_is_merged_only_when_next_lacks_commits_of_it(self):
        for status in ("ahead", "diverged"):
            self.assertEqual(plan.sync_decision(status), "merge")
        for status in ("identical", "behind"):
            self.assertEqual(plan.sync_decision(status), "none")
        self.assertEqual(plan.sync_decision(None), "report")


class GroupTest(unittest.TestCase):
    def test_group_numbers_come_from_the_trailer(self):
        msg = lambda m: {"commit": {"message": m}}
        self.assertEqual(plan.group_numbers(msg("Merge pull request #5 from o/b\n\nT\n\nNext-group: 3,5")), [3, 5])
        self.assertEqual(plan.group_numbers(msg("Merge pull request #5 from o/b")), [])
        self.assertEqual(plan.group_numbers({}), [])


class SyncAndRevertCommitTest(unittest.TestCase):
    def commit(self, message, parents):
        return {"commit": {"message": message}, "parents": [{"sha": p} for p in parents]}

    def test_a_sync_merge_has_the_syncs_message_and_two_parents(self):
        self.assertTrue(plan.is_sync_merge(self.commit("Merge main into next", "ab"), "main", "next"))
        self.assertFalse(plan.is_sync_merge(self.commit("Merge main into next", "a"), "main", "next"))
        self.assertFalse(plan.is_sync_merge(self.commit("Merge dev into next", "ab"), "main", "next"))
        self.assertFalse(plan.is_sync_merge(self.commit("Merge pull request #3 from o/b", "ab"), "main", "next"))

    def test_a_revert_commit_is_the_watchs_with_one_parent(self):
        self.assertTrue(plan.is_revert_commit(self.commit("Revert #4, #5\n\nThis reverts x", "a")))
        self.assertFalse(plan.is_revert_commit(self.commit("Revert #4", "ab")))
        self.assertFalse(plan.is_revert_commit(self.commit("Fix", "a")))

    def test_files_changed_by_the_merge_and_changed_again_since(self):
        before, merged = {"a": 1, "b": 2, "z": 0}, {"a": 9, "c": 3, "z": 0}   # a changed, b deleted, c added
        self.assertEqual(plan.untouched_since(before, merged, {**merged, "d": 4}), (["a", "b", "c"], []))
        self.assertEqual(plan.untouched_since(before, merged, {"a": 5, "c": 3, "z": 0}), (["a", "b", "c"], ["a"]))
        self.assertEqual(plan.untouched_since(before, merged, {**merged, "b": 2}), (["a", "b", "c"], ["b"]))

    def test_tree_entries_keep_the_type_of_a_submodule(self):
        self.assertEqual((plan.entry_type("160000"), plan.entry_type("100644"), plan.entry_type("120000")),
                         ("commit", "blob", "blob"))

    def test_a_restore_that_github_may_refuse_is_named(self):
        ok = ("100644", "x")
        self.assertEqual(plan.unsafe_restore({"a": ok}, {"a": ("100644", "y")}, {"a": ("100644", "y")}), "")
        self.assertIn("submodule", plan.unsafe_restore({"s": ("160000", "1")}, {"s": ("160000", "2")}, {"s": ("160000", "2")}))
        self.assertIn("submodule", plan.unsafe_restore({}, {"s": ("160000", "2")}, {"s": ("160000", "2")}))
        self.assertIn("directory", plan.unsafe_restore({"p": ok}, {"p/q": ok}, {"p/q": ok}))   # file -> directory
        self.assertIn("directory", plan.unsafe_restore({"p/q": ok}, {"p": ok}, {"p": ok}))    # directory -> file
        self.assertEqual(plan.unsafe_restore({}, {"d/f": ok}, {"d/f": ok, "d/g": ok}), "")


if __name__ == "__main__":
    unittest.main()
