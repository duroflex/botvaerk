import datetime
import json
import os
import tempfile
import unittest

import learning_signals as ls

SINCE, UNTIL = datetime.date(2026, 12, 11), datetime.date(2026, 12, 12)


def pr(n, created, merged, body=""):
    return {"number": n, "created_at": created, "merged_at": merged, "updated_at": merged or created, "body": body}


def commit(when, parents=1, message="fix"):
    return {"commit": {"committer": {"date": when}, "message": message}, "parents": [{}] * parents}


def comment(body):
    return {"body": body}


class FakeGh:
    def __init__(self):
        self.prs = [
            pr(1, "2026-12-11T08:00:00Z", "2026-12-11T10:00:00Z", "Closes #10"),   # 2 h, QA FAIL on the linked issue
            pr(2, "2026-12-10T08:00:00Z", "2026-12-11T20:00:00Z"),   # 36 h, rework + QA FAIL
            pr(3, "2026-12-09T08:00:00Z", "2026-12-10T10:00:00Z"),   # merged before the window
            pr(4, "2026-12-11T08:00:00Z", None),                     # closed, not merged
            pr(5, "2026-12-11T08:00:00Z", "2026-12-12T00:00:00Z"),   # merged at the end bound: outside
        ]
        self.commits = {
            1: [commit("2026-12-11T07:00:00Z"), commit("2026-12-11T09:00:00Z"),
                commit("2026-12-11T09:10:00Z", parents=2), commit("2026-12-11T09:20:00Z", message="Merge branch 'main'")],
            2: [commit("2026-12-10T09:00:00Z"), commit("2026-12-10T12:00:00Z"), commit("2026-12-11T09:00:00Z"),
                commit("2026-12-11T10:00:00Z")],
        }
        self.comments = {
            1: [comment("**Verdict: PASS**")],
            10: [comment("| AC1 | PASS | x |\nOverall: FAIL"), comment("Overall: PASS | FAIL")],
            2: [comment("Verdict: FAIL (missing test)"), comment("```\nVerdict: FAIL\n```"), comment("chat")],
        }
        self.paths = []

    def __call__(self, path):
        self.paths.append(path)
        n = int(path.split("/")[4]) if "/pulls/" in path or "/issues/" in path else None
        if "/pulls?" in path:
            return self.prs
        if path.endswith(f"/pulls/{n}/commits?per_page=100&page=1"):
            return self.commits[n]
        if "/comments" in path:
            return self.comments[n]
        if "/commits?sha=main" in path:
            return [{"sha": "aaa"}, {"sha": "bbb"}]
        if "check-runs" in path:
            red = "aaa" in path
            return {"check_runs": [{"conclusion": "failure" if red else "success"}, {"conclusion": "timed_out" if red else None}]}
        raise AssertionError(path)


class Collect(unittest.TestCase):
    def setUp(self):
        self.gh = FakeGh()
        self.s = ls.collect("o/r", SINCE, UNTIL, gh=self.gh)

    def test_counts(self):
        self.assertEqual(self.s["merged_prs"], 2)
        self.assertEqual(self.s["merged_pr_numbers"], [1, 2])
        self.assertEqual(self.s["rework_prs"], [2])          # 3 commits after open
        self.assertEqual(self.s["qa_fail_prs"], [1, 2])      # 1: Overall: FAIL on its linked issue; fenced FAIL does not count
        self.assertEqual(self.s["red_checks_on_main"], 2)    # failure and timed_out on aaa

    def test_median_lead_time(self):
        self.assertEqual(self.s["lead_time_median_hours"], 19.0)

    def test_no_prs_gives_no_median(self):
        self.gh.prs = []
        s = ls.collect("o/r", SINCE, UNTIL, gh=self.gh)
        self.assertEqual((s["merged_prs"], s["lead_time_median_hours"]), (0, None))


class Output(unittest.TestCase):
    def test_summary_lines(self):
        s = ls.collect("o/r", SINCE, UNTIL, gh=FakeGh())
        text = ls.summary(s)
        self.assertIn("Merged PRs: 2", text)
        self.assertIn("QA FAIL verdicts: 2 PRs [1, 2]", text)
        self.assertIn("19.0 h", text)

    def test_pages_stops_on_short_page_and_stop_item(self):
        calls = []

        def gh(path):
            calls.append(path)
            return [{"u": 1}] * 100
        got = ls.pages(gh, "x?a=1", stop=lambda i: True)
        self.assertEqual((len(got), len(calls)), (100, 1))

    def test_main_writes_json(self):
        out = tempfile.mkdtemp()
        orig = ls.collect
        ls.collect = lambda repo, since, until: orig(repo, since, until, gh=FakeGh())
        try:
            self.assertEqual(ls.main(["--repo", "o/r", "--until", "2026-12-12", "--out", out]), 0)
        finally:
            ls.collect = orig
        with open(os.path.join(out, "2026-12-12.json")) as f:
            self.assertEqual(json.load(f)["merged_prs"], 2)


if __name__ == "__main__":
    unittest.main()
