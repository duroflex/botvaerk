import datetime
import os
import unittest

import learning_ledger as ll

TODAY = datetime.date(2026, 12, 12)
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def lesson(id, words=10, **kw):
    return {"id": id, "role": "qa", "area": "ci", "status": "proposed", "usefulness": "0",
            "date": "2026-12-12", "occurrences": "1", "body": " ".join(["w"] * words), **kw}


def ids(lessons):
    return [l["id"] for l in lessons]


class Parse(unittest.TestCase):
    def test_front_matter_and_body(self):
        meta, body = ll.parse("---\nid: a\nfiles: x.py, y.py\n---\nProblem: p\n")
        self.assertEqual(meta, {"id": "a", "files": "x.py, y.py"})
        self.assertEqual(body, "Problem: p")

    def test_no_front_matter(self):
        self.assertEqual(ll.parse("just text"), ({}, "just text"))

    def test_seed_lessons_are_valid(self):
        lessons = ll.load(os.path.join(ROOT, "learning", "ledger"))
        self.assertGreaterEqual(len(lessons), 9)
        for l in lessons:
            self.assertEqual(l["status"], "proposed")
            self.assertTrue(l["body"])
            datetime.date.fromisoformat(l["date"])


class Select(unittest.TestCase):
    def pick(self, lessons, **kw):
        return ids(ll.select(lessons, "qa", "ci", today=TODAY, **kw))

    def test_ranks_by_usefulness_times_recency(self):
        old_useful = lesson("old", usefulness="3", date="2025-12-12")   # 4 x 2^-4 = 0.25
        fresh_plain = lesson("fresh", usefulness="0")                   # 1
        voted = lesson("voted", usefulness="2")                         # 3
        self.assertEqual(self.pick([old_useful, fresh_plain, voted]), ["voted", "fresh", "old"])

    def test_filters_tags_and_archived(self):
        lessons = [lesson("ok"), lesson("any", role="any", area="any"), lesson("other", role="dev", area="docs"),
                   lesson("gone", status="retired"), lesson("rev", status="reverted")]
        self.assertEqual(sorted(self.pick(lessons)), ["any", "ok"])

    def test_comma_list_tags_match_any_given_filter(self):
        lessons = [lesson("roles", role="dev, qa", area="docs"), lesson("areas", role="dev", area="ci,docs"),
                   lesson("none", role="dev", area="docs")]
        self.assertEqual(sorted(self.pick(lessons)), ["areas", "roles"])

    def test_files_and_failure_type_filters(self):
        lessons = [lesson("f", role="dev", area="docs", files="scripts/a.py, .github/workflows"),
                   lesson("t", role="dev", area="docs", failure_type="stale-state, wip"),
                   lesson("none", role="dev", area="docs")]
        got = ids(ll.select(lessons, "qa", "ci", files="scripts/a.py,.github/workflows/x.yml",
                            failure_type="wip", today=TODAY))
        self.assertEqual(sorted(got), ["f", "t"])

    def test_more_matching_tags_rank_higher(self):
        lessons = [lesson("one-hit", area="docs", usefulness="5"), lesson("two-hits", usefulness="0")]
        self.assertEqual(self.pick(lessons), ["two-hits", "one-hit"])

    def test_negative_usefulness_is_clamped_and_ties_go_to_newest(self):
        lessons = [lesson("old", usefulness="-5", date="2026-01-01"), lesson("new", usefulness="-2", date="2026-12-01"),
                   lesson("good", usefulness="0", date="2026-01-01")]
        self.assertEqual(self.pick(lessons), ["good", "new", "old"])

    def test_soft_budget_stops_after_overshoot(self):
        lessons = [lesson("a", 60, usefulness="2"), lesson("b", 60, usefulness="1"), lesson("c", 60)]
        self.assertEqual(self.pick(lessons, budget_words=100), ["a", "b"])  # b crosses 100, c is not loaded
        self.assertEqual(self.pick(lessons, budget_words=60), ["a"])

    def test_nothing_is_dropped_when_budget_is_large(self):
        self.assertEqual(len(self.pick([lesson(str(i)) for i in range(50)])), 50)


class Promote(unittest.TestCase):
    def test_three_occurrences_not_yet_promoted(self):
        lessons = [lesson("two", occurrences="2"), lesson("three", occurrences="3"),
                   lesson("done", occurrences="5", promoted="scripts/x.py"),
                   lesson("dead", occurrences="4", status="retired")]
        self.assertEqual(ids(ll.to_promote(lessons)), ["three"])


if __name__ == "__main__":
    unittest.main()
