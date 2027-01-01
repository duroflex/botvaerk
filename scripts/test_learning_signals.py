import datetime
import json
import os
import tempfile
import unittest

import learning_signals as ls
from botvaerk_forge.fake import FakeForge

SINCE, UNTIL = datetime.date(2026, 12, 11), datetime.date(2026, 12, 12)


def pr(n, created, merged, body=""):
    return {"number": n, "state": "closed", "created_at": created, "merged_at": merged, "updated_at": merged or created, "body": body}


def commit(when, parents=1, message="fix"):
    return {"commit": {"committer": {"date": when}, "message": message}, "parents": [{}] * parents}


def comment(body):
    return {"body": body}


def fake():
    forge = FakeForge(
        prs={p["number"]: p for p in [
            pr(1, "2026-12-11T08:00:00Z", "2026-12-11T10:00:00Z", "Closes #10"),   # 2 h, QA FAIL on the linked issue
            pr(2, "2026-12-10T08:00:00Z", "2026-12-11T20:00:00Z"),   # 36 h, rework + QA FAIL
            pr(3, "2026-12-09T08:00:00Z", "2026-12-10T10:00:00Z"),   # merged before the window
            pr(4, "2026-12-11T08:00:00Z", None),                     # closed, not merged
            pr(5, "2026-12-11T08:00:00Z", "2026-12-12T00:00:00Z"),   # merged at the end bound: outside
        ]},
        pr_commits={
            1: [commit("2026-12-11T07:00:00Z"), commit("2026-12-11T09:00:00Z"),
                commit("2026-12-11T09:10:00Z", parents=2), commit("2026-12-11T09:20:00Z", message="Merge branch 'main'")],
            2: [commit("2026-12-10T09:00:00Z"), commit("2026-12-10T12:00:00Z"), commit("2026-12-11T09:00:00Z"),
                commit("2026-12-11T10:00:00Z")],
        },
        comments={
            1: [comment("**Verdict: PASS**")],
            10: [comment("| AC1 | PASS | x |\nOverall: FAIL"), comment("Overall: PASS | FAIL")],
            2: [comment("Verdict: FAIL (missing test)"), comment("```\nVerdict: FAIL\n```"), comment("chat")],
        },
        main_commits={"main": [{"sha": "aaa"}, {"sha": "bbb"}]},
        commit_checks={"aaa": [{"conclusion": "failure"}, {"conclusion": "timed_out"}],
                       "bbb": [{"conclusion": "success"}, {"conclusion": None}]})
    return forge


class Collect(unittest.TestCase):
    def setUp(self):
        self.forge = fake()
        self.s = ls.collect("o/r", SINCE, UNTIL, forge=self.forge)

    def test_counts(self):
        self.assertEqual(self.s["merged_prs"], 2)
        self.assertEqual(self.s["merged_pr_numbers"], [1, 2])
        self.assertEqual(self.s["rework_prs"], [2])          # 3 commits after open
        self.assertEqual(self.s["qa_fail_prs"], [1, 2])      # 1: Overall: FAIL on its linked issue; fenced FAIL does not count
        self.assertEqual(self.s["red_checks_on_main"], 2)    # failure and timed_out on aaa

    def test_median_lead_time(self):
        self.assertEqual(self.s["lead_time_median_hours"], 19.0)

    def test_no_prs_gives_no_median(self):
        self.forge.prs = {}
        s = ls.collect("o/r", SINCE, UNTIL, forge=self.forge)
        self.assertEqual((s["merged_prs"], s["lead_time_median_hours"]), (0, None))


class Output(unittest.TestCase):
    def test_summary_lines(self):
        s = ls.collect("o/r", SINCE, UNTIL, forge=fake())
        text = ls.summary(s)
        self.assertIn("Merged PRs: 2", text)
        self.assertIn("QA FAIL verdicts: 2 PRs [1, 2]", text)
        self.assertIn("19.0 h", text)

    def test_main_writes_json(self):
        out = tempfile.mkdtemp()
        orig = ls.collect
        ls.collect = lambda repo, since, until: orig(repo, since, until, forge=fake())
        try:
            self.assertEqual(ls.main(["--repo", "o/r", "--until", "2026-12-12", "--out", out]), 0)
        finally:
            ls.collect = orig
        with open(os.path.join(out, "2026-12-12.json")) as f:
            self.assertEqual(json.load(f)["merged_prs"], 2)


if __name__ == "__main__":
    unittest.main()
