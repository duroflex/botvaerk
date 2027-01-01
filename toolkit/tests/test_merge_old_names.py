"""What the version before the rename (#535) left behind is still read; only new names are written."""
import unittest

from botvaerk_forge.fake import FakeForge
from botvaerk_merge import compat, plan, report, wake

CFG = {"base": "main"}
HEAD = "a" * 40
BOT = {"login": "github-actions[bot]", "type": "Bot"}


class OldNames(unittest.TestCase):
    def test_a_default_label_also_means_the_old_one_and_a_chosen_one_only_itself(self):
        self.assertEqual(compat.labels("merge:unblock"), {"merge:unblock", compat.OLD_UNBLOCK_LABEL})
        self.assertEqual(compat.labels("mine"), {"mine"})

    def test_the_group_of_an_old_landing_is_read(self):
        message = "Merge pull request #41 from o/claude/x\n\nT\n\nNext-group: 41,42"
        self.assertEqual(plan.group_numbers({"commit": {"message": message}}), [41, 42])

    def test_an_old_red_issue_and_its_marker_are_found(self):
        issue = {"number": 3, "state": "open", "user": BOT, "labels": [{"name": compat.OLD_RED_LABEL}],
                 "title": "next is red: " + HEAD[:7], "body": f"<!-- next-revert-failed: {HEAD} -->"}
        forge = FakeForge(issues={3: issue})
        self.assertEqual(report.find(forge, HEAD)["number"], 3)
        self.assertTrue(report.revert_failed(forge, HEAD))

    def test_an_old_marker_branch_is_seen_and_removed(self):
        old = compat.OLD_BRANCH_PREFIX + "queue-waiting/main"
        forge = FakeForge(branches={"main": HEAD, old: HEAD})
        self.assertEqual(wake.waiting(forge, CFG), [old])
        wake.mark(forge, CFG, True)
        self.assertEqual(sorted(forge.branches), ["main", old])   # no second marker
        wake.mark(forge, CFG, False)
        self.assertEqual(sorted(forge.branches), ["main"])


if __name__ == "__main__":
    unittest.main()
