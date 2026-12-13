import datetime
import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.weekly_flow_metrics import FlowMetrics
from botvaerk_checks.context.fixture import FixtureContext
from botvaerk_checks.lib import flow

NOW = datetime.datetime(2026, 12, 14, 12, tzinfo=datetime.timezone.utc)


def at(days_ago):
    return (NOW - datetime.timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def item(n, labels=("stage:build", "class:standard"), age=1, state="open", closed_ago=None, events=None, texts=("",), **kw):
    ev = [{"label": "stage:build", "action": "labeled", "at": at(age)}] if "stage:build" in labels and events is None else (events or [])
    d = {"number": n, "title": "t", "state": state, "state_reason": "completed" if state == "closed" else None,
         "labels": list(labels), "created_at": at(age + 1), "closed_at": at(closed_ago) if closed_ago is not None else None,
         "assignees": [], "texts": list(texts), "events": ev}
    return {**d, **kw}


def done(n, cycle, closed_ago=3, cls="class:standard"):
    return item(n, labels=(cls,), age=cycle + closed_ago, state="closed", closed_ago=closed_ago,
                events=[{"label": "stage:build", "action": "labeled", "at": at(cycle + closed_ago)}])


def run(items, profile="", queue=None):
    data = {"flow_data": {"items": items, "now": NOW.isoformat(), "runner_queue": queue}, "profile_text": profile}
    return FlowMetrics().run(FixtureContext(data))


class PureTest(unittest.TestCase):
    def test_percentile_nearest_rank(self):
        self.assertEqual([flow.percentile(range(1, 11), p) for p in (50, 85, 95)], [5, 9, 10])
        self.assertIsNone(flow.percentile([], 50))

    def test_threshold_fallback_and_p85(self):
        pol = flow.DEFAULTS
        self.assertEqual(flow.threshold("standard", {}, [1, 2], pol), (14, "default"))
        self.assertEqual(flow.threshold("standard", {}, list(range(1, 11)), pol), (9, "p85 of all"))
        self.assertEqual(flow.threshold("standard", {"standard": [2] * 10}, list(range(1, 11)), pol), (2, "p85 of the class"))

    def test_policy_from_profile(self):
        class P:
            @staticmethod
            def bullets(t):
                return ["WIP cap: 2", "Target age standard: 10 days", "Little tolerance: 2.5", "bogus"]
        p = flow.policy_from_profile(P)
        self.assertEqual((p["wip_cap"], p["target_age"]["standard"], p["little_tolerance"]), (2, 10, 2.5))

    def test_blocked_spans_replay(self):
        i = item(1, labels=("blocked:ci-queue",), events=[
            {"label": "blocked:ci-queue", "action": "labeled", "at": at(5)},
            {"label": "blocked:ci-queue", "action": "unlabeled", "at": at(4)},
            {"label": "blocked:ci-queue", "action": "labeled", "at": at(1)}])
        self.assertEqual([(r, round(flow.days(e - s))) for r, s, e in flow.blocked_spans(i, NOW)], [("ci-queue", 1), ("ci-queue", 1)])

    def test_metrics(self):
        items = [done(n, 2) for n in range(1, 5)] + [item(9, labels=("stage:build", "class:standard"), age=2)]
        m = flow.metrics(items, NOW, flow.DEFAULTS)
        self.assertEqual((m["cycle_p50"], m["window_done"], m["wip"], m["wip_build"]), (2, 4, 1, 1))
        self.assertAlmostEqual(m["throughput_week"], 1.0)
        self.assertEqual(m["flow_efficiency"], 1.0)

    def test_flow_efficiency_and_waiting(self):
        d = done(1, 4)
        d["events"] += [{"label": "blocked:external", "action": "labeled", "at": at(6)},
                        {"label": "blocked:external", "action": "unlabeled", "at": at(5)}]
        w = item(2, labels=("stage:build", "class:standard", "blocked:waiting-on-owner"), age=3,
                 events=[{"label": "blocked:waiting-on-owner", "action": "labeled", "at": at(2)}])
        m = flow.metrics([d, w], NOW, flow.DEFAULTS)
        self.assertAlmostEqual(m["flow_efficiency"], 0.75)
        self.assertEqual(m["waiting_on_owner"], 1)
        self.assertAlmostEqual(m["waiting_on_owner_oldest_days"], 2)
        self.assertAlmostEqual(m["blocked_days_by_reason"]["external"], 1)

    def test_render_has_all_metrics(self):
        items = [done(n, 2) for n in range(1, 5)]
        m = flow.metrics(items, NOW, flow.DEFAULTS)
        text = "\n".join(flow.render(m, items, []))
        for word in ("Cycle time p50", "Throughput", "WIP", "Little", "Flow efficiency", "Blocked days", "Waiting on owner", "holds"):
            self.assertIn(word, text)


class CheckTest(unittest.TestCase):
    def test_pass(self):
        r = run([done(n, 2) for n in range(1, 13)] + [item(99, age=1)])
        self.assertEqual((r.status, r.findings), (Status.PASS, ()))

    def test_skip_without_data(self):
        self.assertEqual(FlowMetrics().run(FixtureContext()).status, Status.SKIP)
        self.assertTrue(run([]).findings[0])

    def test_fail_no_class(self):
        r = run([item(1, labels=("stage:ready",))])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("no class label", r.findings[0])

    def test_two_classes(self):
        self.assertIn("more than one", run([item(1, labels=("stage:ready", "class:standard", "class:expedite"))]).findings[0])

    def test_blocked_without_reason_and_owner(self):
        r = run([item(1, labels=("stage:build", "class:standard", "blocked"))])
        self.assertTrue(any("without a reason" in f for f in r.findings))
        r = run([item(2, labels=("stage:build", "class:standard", "blocked:conflict"))])
        self.assertTrue(any("without an owner" in f for f in r.findings))
        ok = run([item(3, labels=("stage:build", "class:standard", "blocked:conflict"), texts=("", "Unblock owner: @dev"))])
        self.assertEqual(ok.status, Status.PASS)
        ok = run([item(4, labels=("stage:build", "class:standard", "blocked:waiting-on-owner"))])
        self.assertEqual(ok.status, Status.PASS)

    def test_over_age_unparked_fails_default_threshold(self):
        r = run([item(1, age=20)])
        self.assertTrue(any("20 days old, over its 14 days (default)" in f for f in r.findings))

    def test_over_age_uses_p85_with_enough_samples(self):
        samples = [done(n, 2) for n in range(10, 22)]
        self.assertIn("p85", run(samples + [item(1, age=5)]).findings[0])

    def test_parked_is_exempt_but_needs_reason(self):
        parked = item(1, labels=("stage:build", "class:standard", "parked"), age=40)
        self.assertTrue(run([parked]).findings[0].startswith("#1 is parked without a reason"))
        self.assertEqual(run([{**parked, "texts": ["", "Parked: waiting for the vendor"]}]).status, Status.PASS)

    def test_past_due_date(self):
        r = run([item(1, labels=("stage:build", "class:fixed-date", "due:2026-12-01"), age=1)])
        self.assertIn("past its due date", r.findings[0])

    def test_wip_over_cap_and_expedite_exception(self):
        four = [item(n) for n in range(1, 5)]
        self.assertTrue(any("4 items in Build, cap is 3" in f for f in run(four).findings))
        exp = [item(n) for n in range(1, 4)] + [item(5, labels=("stage:build", "class:expedite"))]
        self.assertEqual(run(exp).status, Status.PASS)
        self.assertTrue(any("more than one" in f for f in run(exp + [item(6, labels=("stage:build", "class:expedite"))]).findings))

    def test_runner_queue_lowers_cap_and_profile_overrides(self):
        three = [item(n) for n in range(1, 4)]
        self.assertTrue(any("cap is 2" in f for f in run(three, queue=5).findings))
        self.assertEqual(run(three, "## Flow policy\n- WIP cap: 4\n").status, Status.PASS)

    def test_littles_law_breach(self):
        # 4 done in 28 days (1 per week), cycle 2 days; 3 in flight implies 21 days
        items = [done(n, 2) for n in range(1, 5)] + [item(n, age=1) for n in range(10, 13)]
        r = run(items)
        self.assertTrue(any("Little's law" in f for f in r.findings))
        self.assertEqual(run(items, "## Flow policy\n- Little tolerance: 20\n").status, Status.PASS)


class FetchTest(unittest.TestCase):
    def test_fetch(self):
        issue = {"number": 1, "state": "open", "title": "a", "body": "b", "labels": [{"name": "stage:build"}], "assignees": [{"login": "x"}],
                 "created_at": at(3), "closed_at": None}
        calls = []

        def pages(path):
            calls.append(path)
            if path == "issues?state=open":
                return [issue, {**issue, "number": 2, "pull_request": {}}]
            if path.startswith("issues?state=closed"):
                return [{**issue, "number": 3, "state": "closed", "closed_at": "2000-01-01T00:00:00Z"}]
            if path == "issues/1/events":
                return [{"event": "labeled", "label": {"name": "stage:build"}, "created_at": at(2)}, {"event": "closed", "created_at": at(1)}]
            return [{"body": "Parked: x"}]
        data = flow.fetch(pages, lambda p: {"total_count": 4}, NOW)
        self.assertEqual(data["runner_queue"], 4)
        self.assertEqual([i["number"] for i in data["items"]], [1])
        self.assertEqual(data["items"][0]["events"], [{"label": "stage:build", "action": "labeled", "at": at(2)}])
        self.assertEqual(data["items"][0]["texts"], ["b", "Parked: x"])


if __name__ == "__main__":
    unittest.main()
