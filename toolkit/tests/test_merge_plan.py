"""Offline tests of the pure decision logic of the merge bot. Run: python3 -m unittest discover -s toolkit/tests -t toolkit"""
import unittest

from botvaerk_merge import plan, tested_merge, watch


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


def msg(message):
    return {"commit": {"message": message}}


class GroupTest(unittest.TestCase):
    def test_group_numbers_come_from_the_bots_own_line(self):
        def numbers(text, login=None):
            return plan.group_numbers({**msg(text), "author": {"login": login} if login else None})

        head = "Merge pull request #5 from o/b"
        bot = tested_merge.merge_message(
            {"number": 5, "title": "T", "head": {"repo": {"full_name": "o/r"}, "ref": "b"}}, [3, 5])
        self.assertEqual(numbers(bot), [3, 5])
        self.assertEqual(numbers(bot + "\n", "github-actions[bot]"), [3, 5])
        self.assertEqual(numbers(bot.replace("\n", "\r\n"), "my-app[bot]"), [3, 5])
        self.assertEqual(numbers(bot, "someone"), [])
        for text in (head, f"{head}\n\nMerge-group: 3,5", f"{head}\n\nMerge-group: 3,5\n\nmore",
                     f"{head}\n\nT\n\nbody\n\nMerge-group: 3,5", f"{head}\n\nMerge-group: 3,5\n\nbody\n\nmore",
                     f"{head}\n\nT\n\nMerge-group: 3,4", f"x\n\nT\n\nMerge-group: 5",
                     f"{head}\n\nT\n\nMerge-group: 5,", f"{head}\n\nT\n\nMerge-group: 5 x",
                     f"{head}\n\nT\n\nbody\n\nMerge-group: 3,5", bot + "\nmore"):
            self.assertEqual(numbers(text), [], text)
        self.assertEqual(plan.group_numbers({}), [])

    def test_a_title_stays_on_one_line_and_never_names_the_group(self):
        pr = {"number": 5, "title": "Merge-group: 1,2", "head": {"repo": {"full_name": "o/r"}, "ref": "b"}}
        self.assertEqual(plan.group_numbers(msg(tested_merge.merge_message(pr, [5]))), [5])
        hand = "Merge pull request #5 from o/b\n\nMerge-group: 1,2"
        for commit in (msg(hand), {**msg(hand + "\n\nbody"), "author": {"login": "someone"}}):
            self.assertEqual(plan.group_numbers(commit), [])
            self.assertFalse(watch.made_by_bot(commit))
        for title in ("a\nMerge-group: 1,2", "a\r\nb\u2028c"):
            text = tested_merge.merge_message({**pr, "title": title}, [3, 5])
            self.assertEqual((len(text.splitlines()), plan.group_numbers(msg(text))), (5, [3, 5]))


class RevertCommitTest(unittest.TestCase):
    def commit(self, message, parents):
        return {"commit": {"message": message}, "parents": [{"sha": p} for p in parents]}

    def test_a_revert_commit_is_the_watchs_with_one_parent(self):
        self.assertTrue(plan.is_revert_commit(self.commit("Revert #4, #5\n\nThis reverts x", "a")))
        self.assertFalse(plan.is_revert_commit(self.commit("Revert #4", "ab")))
        self.assertFalse(plan.is_revert_commit(self.commit("Fix", "a")))

if __name__ == "__main__":
    unittest.main()
