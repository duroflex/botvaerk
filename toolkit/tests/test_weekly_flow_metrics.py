import datetime
import re
import unittest

from types import SimpleNamespace

from botvaerk_checks.config import Profile
from botvaerk_checks.lib import flow

NOW = datetime.datetime(2026, 12, 14, 12, tzinfo=datetime.timezone.utc)


def at(days_ago):
    return (NOW - datetime.timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def item(n, labels=("stage:build", "class:standard"), age=1, state="open", closed_ago=None, events=None, texts=("",), **kw):
    ev = [{"label": "stage:build", "action": "labeled", "at": at(age)}] if "stage:build" in labels and events is None else (events or [])
    d = {"number": n, "state": state, "state_reason": "completed" if state == "closed" else None,
         "labels": list(labels), "created_at": at(age), "closed_at": at(closed_ago) if closed_ago is not None else None,
         "texts": list(texts), "events": ev}
    return {**d, **kw}


def pr(cycle, merged_ago=3):
    return {"created_at": at(cycle + merged_ago), "merged_at": at(merged_ago)}


def run(items, profile="", queue=None, prs=()):
    m = flow.metrics(items, NOW, flow.policy_from_profile(Profile(profile)), queue, prs)
    found = flow.findings(items, m)
    return SimpleNamespace(status="FAIL" if found else "PASS", findings=tuple(found))


class PureTest(unittest.TestCase):
    def test_percentile_nearest_rank(self):
        self.assertEqual([flow.percentile(range(1, 11), p) for p in (50, 85, 95)], [5, 9, 10])
        self.assertIsNone(flow.percentile([], 50))

    def test_policy_from_profile(self):
        class P:
            @staticmethod
            def bullets(t):
                return ["WIP cap: 2", "Target age standard: 10 days", "bogus"]
        p = flow.policy_from_profile(P)
        self.assertEqual((p["wip_cap"], p["target_age"]["standard"]), (2, 10))

    def test_blocked_spans_replay(self):
        i = item(1, labels=("blocked:ci-queue",), events=[
            {"label": "blocked:ci-queue", "action": "labeled", "at": at(5)},
            {"label": "blocked:ci-queue", "action": "unlabeled", "at": at(4)},
            {"label": "blocked:ci-queue", "action": "labeled", "at": at(1)}])
        self.assertEqual([(r, round(flow.days(e - s))) for r, s, e in flow.blocked_spans(i, NOW)], [("ci-queue", 1), ("ci-queue", 1)])

    def test_metrics(self):
        items = [item(9, labels=("stage:build", "class:standard"), age=2)]
        m = flow.metrics(items, NOW, flow.DEFAULTS, prs=[pr(2) for _ in range(4)] + [pr(2, merged_ago=40)])
        self.assertEqual((m["cycle_p50"], m["window_done"], m["wip"], m["wip_build"]), (2, 4, 1, 1))
        self.assertAlmostEqual(m["throughput_week"], 1.0)

    def test_blocked_and_waiting(self):
        d = item(1, labels=("class:standard",), state="closed", closed_ago=3,
                 events=[{"label": "blocked:external", "action": "labeled", "at": at(6)},
                         {"label": "blocked:external", "action": "unlabeled", "at": at(5)}])
        w = item(2, labels=("stage:build", "class:standard", "blocked:waiting-on-owner"), age=3,
                 events=[{"label": "blocked:waiting-on-owner", "action": "labeled", "at": at(2)}])
        m = flow.metrics([d, w], NOW, flow.DEFAULTS, prs=[pr(4)])
        self.assertEqual(m["waiting_on_owner"], 1)
        self.assertAlmostEqual(m["waiting_on_owner_oldest_days"], 2)
        self.assertAlmostEqual(m["blocked_days_by_reason"]["external"], 1)

    def test_render_has_all_metrics(self):
        items = []
        m = flow.metrics(items, NOW, flow.DEFAULTS, prs=[pr(2) for _ in range(4)])
        text = "\n".join(flow.render(m, items, []))
        for word in ("PR cycle time p50", "Throughput", "WIP", "Blocked days", "Waiting on owner", "Intangible share", "holds"):
            self.assertIn(word, text)


class FindingsTest(unittest.TestCase):
    def test_pass(self):
        r = run([item(99, age=1)], prs=[pr(2) for _ in range(12)])
        self.assertEqual((r.status, r.findings), ("PASS", ()))

    def test_fail_no_class(self):
        r = run([item(1, labels=("stage:ready",))])
        self.assertEqual(r.status, "FAIL")
        self.assertIn("no class label", r.findings[0])

    def test_closed_issue_without_class_not_flagged(self):
        r = run([item(1, labels=("stage:deliver",), state="closed", closed_ago=2), item(2, age=1)])
        self.assertEqual((r.status, r.findings), ("PASS", ()))

    def test_age_counts_from_first_build_label_not_creation(self):
        old_backlog = item(1, age=1, created_at=at(200))  # created long ago, pulled into Build 1 day ago
        self.assertEqual(run([old_backlog]).findings, ())
        ready_then_build = item(2, events=[{"label": "stage:ready", "action": "labeled", "at": at(20)},
                                           {"label": "stage:build", "action": "labeled", "at": at(1)}])
        self.assertEqual(run([ready_then_build]).findings, ())
        no_events = item(3, events=[], created_at=at(20))  # no label event: falls back to creation
        self.assertTrue(any("20 days old" in f for f in run([no_events]).findings))
        only_ready = item(4, labels=("stage:ready", "class:standard"), events=[{"label": "stage:ready", "action": "labeled", "at": at(3)}])
        self.assertEqual(flow.started_at(only_ready), flow.ts(at(3)))

    def test_two_classes(self):
        self.assertIn("more than one", run([item(1, labels=("stage:ready", "class:standard", "class:expedite"))]).findings[0])

    def test_blocked_without_reason_and_owner(self):
        r = run([item(1, labels=("stage:build", "class:standard", "blocked"))])
        self.assertTrue(any("without a reason" in f for f in r.findings))
        r = run([item(2, labels=("stage:build", "class:standard", "blocked:conflict"))])
        self.assertTrue(any("without an owner" in f for f in r.findings))
        ok = run([item(3, labels=("stage:build", "class:standard", "blocked:conflict"), texts=("", "Unblock owner: @dev"))])
        self.assertEqual(ok.status, "PASS")
        ok = run([item(4, labels=("stage:build", "class:standard", "blocked:waiting-on-owner"))])
        self.assertEqual(ok.status, "PASS")

    def test_over_age_unparked_fails_default_threshold(self):
        r = run([item(1, age=20)])
        self.assertTrue(any("20 days old, over its 14 days" in f for f in r.findings))

    def test_profile_sets_target_age(self):
        self.assertEqual(run([item(1, age=20)], "## Flow policy\n- Target age standard: 30 days\n").status, "PASS")

    def test_parked_is_exempt_but_needs_reason(self):
        parked = item(1, labels=("stage:build", "class:standard", "parked"), age=40)
        self.assertTrue(run([parked]).findings[0].startswith("#1 is parked without a reason"))
        self.assertEqual(run([{**parked, "texts": ["", "Parked: waiting for the vendor"]}]).status, "PASS")

    def test_defect_class_accepted_and_fixed_date_not(self):
        self.assertEqual(flow.item_class(item(1, labels=("class:defect",))), "defect")
        self.assertIsNone(flow.item_class(item(2, labels=("class:fixed-date",))))
        self.assertEqual(flow.DEFAULTS["target_age"]["defect"], 5)
        self.assertTrue(any("6 days old, over its 5 days" in f for f in run([item(3, labels=("stage:build", "class:defect"), age=6)]).findings))
        self.assertEqual(run([item(4, labels=("stage:build", "class:defect"), age=4)]).status, "PASS")

    def _done(self, intangible, other):
        mk = lambda n, c: item(n, labels=(f"class:{c}",), state="closed", closed_ago=2)
        return [mk(n, "intangible") for n in range(intangible)] + [mk(100 + n, "standard") for n in range(other)]

    def _floor(self, items):
        return [f for f in run(items).findings if "intangible is" in f]

    def test_intangible_floor_flags_below(self):
        f = self._floor(self._done(0, 5))
        self.assertEqual(f, ["intangible is 0% of the last 28 days' finished work, below the 10% floor: pull an intangible item next"])

    def test_intangible_floor_at_or_above_does_not_flag(self):
        self.assertEqual(self._floor(self._done(1, 9)), [])  # exactly 10%
        self.assertEqual(self._floor(self._done(3, 3)), [])

    def test_intangible_floor_needs_five_items(self):
        self.assertEqual(self._floor(self._done(0, 4)), [])

    def test_intangible_floor_ignores_outside_window_and_not_completed(self):
        old = [item(n, labels=("class:standard",), state="closed", closed_ago=40) for n in range(5)]
        wontfix = [{**i, "state_reason": "not_planned"} for i in self._done(0, 5)]
        self.assertEqual(self._floor(old + wontfix), [])
        self.assertIsNone(flow.metrics(old, NOW, flow.DEFAULTS)["intangible_share"])

    def test_intangible_floor_from_profile(self):
        self.assertEqual(flow.policy_from_profile(Profile("## Flow policy\n- Intangible floor: 40\n"))["intangible_floor"], 40)
        self.assertEqual(self._floor(self._done(3, 7)), [])
        r = run(self._done(3, 7), "## Flow policy\n- Intangible floor: 40\n")
        self.assertTrue(any("below the 40% floor" in f for f in r.findings))

    def test_wip_over_cap_and_expedite_exception(self):
        four = [item(n) for n in range(1, 5)]
        self.assertTrue(any("4 items in Build, cap is 3" in f for f in run(four).findings))
        exp = [item(n) for n in range(1, 4)] + [item(5, labels=("stage:build", "class:expedite"))]
        self.assertEqual(run(exp).status, "PASS")
        self.assertTrue(any("more than one" in f for f in run(exp + [item(6, labels=("stage:build", "class:expedite"))]).findings))

    def test_runner_queue_lowers_cap_and_profile_overrides(self):
        three = [item(n) for n in range(1, 4)]
        self.assertTrue(any("cap is 2" in f for f in run(three, queue=5).findings))
        self.assertEqual(run(three, "## Flow policy\n- WIP cap: 4\n").status, "PASS")



class FetchTest(unittest.TestCase):
    def test_fetch(self):
        issue = {"number": 1, "state": "open", "title": "a", "body": "b", "labels": [{"name": "stage:build"}, {"name": "parked"}],
                 "created_at": at(3), "closed_at": None}
        calls = []

        def pages(path):
            calls.append(path)
            if path == "issues?state=open":
                return [issue, {**issue, "number": 2, "pull_request": {}}]
            if path.startswith("issues?state=closed"):
                return [{**issue, "number": 3, "state": "closed", "closed_at": "2000-01-01T00:00:00Z"},
                        {**issue, "number": 4, "state": "closed", "closed_at": at(2), "pull_request": {"merged_at": at(2)}},
                        {**issue, "number": 5, "state": "closed", "closed_at": at(2), "pull_request": {"merged_at": None}}]
            if path == "issues/1/events":
                return [{"event": "labeled", "label": {"name": "stage:build"}, "created_at": at(2)}, {"event": "closed", "created_at": at(1)}]
            return [{"body": "Parked: x"}]
        data = flow.fetch(pages, lambda p: {"total_count": 4}, NOW)
        self.assertEqual(data["runner_queue"], 4)
        self.assertEqual([i["number"] for i in data["items"]], [1])
        self.assertEqual(data["prs"], [{"created_at": at(3), "merged_at": at(2)}])
        self.assertEqual(data["items"][0]["events"], [{"label": "stage:build", "action": "labeled", "at": at(2)}])
        self.assertEqual(data["items"][0]["texts"], ["b", "Parked: x"])

    def test_defang_wraps_bare_mentions_only(self):
        self.assertEqual(flow.defang("a @dev and `@ok` and x@y.dk"), "a `@dev` and `@ok` and x@y.dk")

    def test_findings_and_render_have_no_bare_mention(self):
        item_ = {"number": 1, "state": "open", "state_reason": None, "labels": ["stage:build", "class:standard", "blocked:conflict"],
                 "created_at": at(3), "closed_at": None, "texts": [""], "events": []}
        m = flow.metrics([item_], NOW, flow.DEFAULTS)
        found = flow.findings([item_], m)
        self.assertTrue(any("Unblock owner" in f for f in found))
        text = "\n".join(flow.render(m, [item_], found))
        self.assertNotRegex(re.sub(r"`[^`]*`", "", text), r"@\w")

    def test_fetch_spends_calls_only_on_labelled_items(self):
        def issue(n, labels, state="open"):
            return {"number": n, "state": state, "labels": [{"name": x} for x in labels], "created_at": at(3),
                    "closed_at": at(2) if state == "closed" else None, "body": ""}
        calls = []

        def pages(path):
            calls.append(path)
            if path == "issues?state=open":
                return [issue(1, ["stage:build"]), issue(2, ["stage:new"]), issue(3, ["blocked:conflict"]), issue(4, ["parked"])]
            if path.startswith("issues?state=closed"):
                return [issue(5, ["stage:deliver"], "closed"), issue(6, ["stage:build"], "closed")]
            return []
        flow.fetch(pages, lambda p: {"total_count": 0}, NOW)
        self.assertEqual(sorted(c for c in calls if c.startswith("issues/")),
                         ["issues/1/events", "issues/3/comments", "issues/3/events", "issues/4/comments", "issues/4/events",
                          "issues/6/events"])


if __name__ == "__main__":
    unittest.main()
