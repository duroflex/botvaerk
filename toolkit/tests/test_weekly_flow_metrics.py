import contextlib
import datetime
import io
import pathlib
import re
import unittest

from types import SimpleNamespace

from botvaerk_checks.config import Profile
from botvaerk_checks.lib import flow, rules
from .flow_forge import PathForge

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


def run(items, profile="", queue=None, prs=(), waits=None):
    m = flow.metrics(items, NOW, flow.policy_from_profile(Profile(profile)), queue, prs, queue_waits=waits)
    found = flow.findings(items, m)
    return SimpleNamespace(status="FAIL" if found else "PASS", findings=tuple(found))


def hrs(h):
    return (NOW - datetime.timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ")


class OwnerWaitTest(unittest.TestCase):
    def pulls(self, prs, events=(), runs=()):
        def pages(path):
            if path == "pulls?state=open":
                return prs
            if path.endswith("/events"):
                return list(events)
            return []
        return flow.fetch(PathForge(pages, lambda p: {"check_runs": list(runs)}), NOW, owners=["Duroflex"])["waiting"]

    def over(self, waiting=(), items=()):
        m = flow.metrics(list(items), NOW, flow.DEFAULTS, waiting=waiting)
        return m["waiting_over"], flow.findings(list(items), m)

    def pr(self, **kw):
        return {"number": 5, "draft": False, "created_at": hrs(30), "requested_reviewers": [{"login": "duroflex"}],
                "head": {"ref": "x", "sha": "abc"}, "base": {"ref": "next"}, **kw}

    def test_pr_review_requested(self):
        ev = [{"event": "review_requested", "created_at": hrs(30), "requested_reviewer": {"login": "duroflex"}},
              {"event": "review_requested", "created_at": hrs(3), "requested_reviewer": {"login": "duroflex"}},
              {"event": "review_requested", "created_at": hrs(0.5), "requested_reviewer": {"login": "other"}}]
        w = self.pulls([self.pr()], ev)
        self.assertEqual(w, [{"number": 5, "kind": "pr", "since": hrs(3)}])
        o, found = self.over(w)
        self.assertEqual(o, [{"number": 5, "kind": "pr", "since": hrs(3)}])
        self.assertEqual(found, ["PR #5 waits on the owner for over 2 hours: review it, or tell the owner why it is not ready"])
        self.assertEqual(self.over(self.pulls([self.pr()], ev[:1] and [{**ev[1], "created_at": hrs(1)}]))[1], [])

    def test_pr_without_owner_review_is_ignored(self):
        self.assertEqual(self.pulls([self.pr(requested_reviewers=[{"login": "other"}])]), [])

    def test_bot_pr_with_owner_review_requested_does_not_wait(self):
        for u in ({"login": "dependabot[bot]", "type": "Bot"}, {"login": "x[bot]", "type": "User"}):
            self.assertEqual(self.pulls([self.pr(user=u)]), [])

    def main_pr(self, **kw):
        return self.pr(**{"base": {"ref": "main"}, "requested_reviewers": [], "user": {"login": "someone", "type": "User"}, **kw})

    def green(self, h):
        return [{"status": "completed", "conclusion": "success", "completed_at": hrs(h)}]

    def test_base_main_green_non_draft_waits_on_owner(self):
        w = self.pulls([self.main_pr()], runs=self.green(3))
        self.assertEqual(w, [{"number": 5, "kind": "pr", "since": hrs(3)}])
        self.assertEqual(self.over(w)[1], ["PR #5 waits on the owner for over 2 hours: review it, or tell the owner why it is not ready"])
        ev = [{"event": "ready_for_review", "created_at": hrs(2.5)}]
        self.assertEqual(self.pulls([self.main_pr()], ev, self.green(4)), [{"number": 5, "kind": "pr", "since": hrs(2.5)}])

    def test_base_main_just_green_is_not_a_breach(self):
        w = self.pulls([self.main_pr()], runs=self.green(1))
        self.assertEqual(w, [{"number": 5, "kind": "pr", "since": hrs(1)}])
        self.assertEqual(self.over(w), ([], []))

    def test_base_main_red_or_pending_checks_do_not_wait(self):
        self.assertEqual(self.pulls([self.main_pr()], runs=self.green(3) + [{"status": "completed", "conclusion": "failure", "completed_at": hrs(3)}]), [])
        self.assertEqual(self.pulls([self.main_pr()], runs=self.green(3) + [{"status": "in_progress", "conclusion": None}]), [])
        self.assertEqual(self.pulls([self.main_pr()], runs=[]), [])

    def test_base_main_bot_author_does_not_wait(self):
        for u in ({"login": "dependabot[bot]", "type": "Bot"}, {"login": "x[bot]", "type": "User"}):
            self.assertEqual(self.pulls([self.main_pr(user=u)], runs=self.green(3)), [])

    def test_merge_ready_pr_with_owner_review_requested_does_not_wait(self):
        self.assertEqual(self.pulls([self.pr(labels=[{"name": "merge:ready"}])]), [])

    def test_merge_ready_green_pr_to_main_does_not_wait(self):
        self.assertEqual(self.pulls([self.main_pr(labels=[{"name": "merge:ready"}])], runs=self.green(3)), [])

    def test_only_the_merge_ready_pr_is_left_out(self):
        w = self.pulls([self.pr(labels=[{"name": "merge:ready"}]), self.pr(number=6, labels=[{"name": "qa:done"}])])
        self.assertEqual([x["number"] for x in w], [6])

    def test_draft_non_release_and_base_next_do_not_wait(self):
        self.assertEqual(self.pulls([self.main_pr(draft=True)], runs=self.green(3)), [])
        self.assertEqual(self.pulls([self.main_pr(base={"ref": "next"})], runs=self.green(3)), [])

    def test_pr_hit_by_two_rules_appears_once(self):
        w = self.pulls([self.main_pr(requested_reviewers=[{"login": "duroflex"}])], runs=self.green(3))
        self.assertEqual([x["number"] for x in w], [5])

    def test_ready_for_review_resets_the_wait(self):
        old = {"event": "review_requested", "created_at": hrs(30), "requested_reviewer": {"login": "duroflex"}}
        for h, breach in ((1, False), (3, True)):
            w = self.pulls([self.pr()], [old, {"event": "ready_for_review", "created_at": hrs(h)}])
            self.assertEqual(w, [{"number": 5, "kind": "pr", "since": hrs(h)}])
            self.assertEqual(bool(self.over(w)[0]), breach)

    def test_owner_wait_hours_is_fractional(self):
        p = flow.policy_from_profile(Profile("## Flow policy\n- Owner wait hours: 1.5\n"))
        self.assertEqual(p["owner_wait_hours"], 1.5)
        m = flow.metrics([], NOW, p, waiting=[{"number": 5, "kind": "pr", "since": hrs(1.75)}])
        self.assertEqual(m["waiting_over"], [{"number": 5, "kind": "pr", "since": hrs(1.75)}])

    def test_api_error_is_swallowed(self):
        def pages(path):
            if path == "pulls?state=open":
                raise OSError("boom")
            return []
        self.assertEqual(flow.fetch(PathForge(pages, lambda p: {}), NOW, owners=["duroflex"])["waiting"], [])

    def test_issue_waiting_on_owner(self):
        def issue(h):
            return item(3, labels=("blocked:waiting-on-owner",), age=5,
                        events=[{"label": "blocked:waiting-on-owner", "action": "labeled", "at": hrs(h)}])
        o, found = self.over(items=[issue(3)])
        self.assertEqual(o, [{"number": 3, "kind": "issue", "since": hrs(3)}])
        self.assertEqual(found, ["issue #3 waits on the owner for over 2 hours: review it, or tell the owner why it is not ready"])
        self.assertEqual(self.over(items=[issue(1)]), ([], []))

    def test_only_the_current_wait_counts(self):
        label = "blocked:waiting-on-owner"
        ev = [{"label": label, "action": a, "at": hrs(h)} for a, h in (("labeled", 20), ("unlabeled", 10), ("labeled", 3))]
        self.assertEqual(self.over(items=[item(3, labels=(label,), age=5, events=ev)])[0],
                         [{"number": 3, "kind": "issue", "since": hrs(3)}])
        done = item(3, labels=("stage:build", "class:standard"), age=5, events=ev[:2])
        self.assertEqual(self.over(items=[done])[0], [])

    def test_the_notice_is_no_item_text(self):
        def pages(path):
            if path == "issues?state=open":
                return [{"number": 3, "state": "open", "labels": [{"name": "blocked"}], "created_at": hrs(30), "body": "b"}]
            if path == "issues/3/comments":
                return [{"body": flow.WAIT_MARK + "since=x -->\nParked: no"}, {"body": "real"}]
            return []
        self.assertEqual(flow.fetch(PathForge(pages, lambda p: {}), NOW)["items"][0]["texts"], ["b", "real"])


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
        for word in ("PR cycle time p50", "Throughput", "WIP", "Blocked days", "Waiting on owner", "Class share", "holds"):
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
        ok = run([item(4, labels=("stage:build", "class:standard", "blocked:waiting-on-owner"),
                      events=[{"label": "blocked:waiting-on-owner", "action": "labeled", "at": hrs(1)}])])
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

    def _floor(self, items, profile=""):
        return [f for f in run(items, profile).findings if "intangible is" in f]

    def test_quota_flags_under(self):
        self.assertEqual(self._floor(self._done(0, 5)),
                         ["intangible is 0% of finished work by size, below its 20% quota: pull an intangible item next"])

    def test_quota_flags_over(self):
        self.assertEqual(self._floor(self._done(4, 6)),
                         ["intangible is 40%, over its 20% quota: pull defect or standard next"])

    def test_quota_within_tolerance_does_not_flag(self):
        self.assertEqual(self._floor(self._done(3, 17)), [])  # 15%, exactly quota - tolerance
        self.assertEqual(self._floor(self._done(1, 4)), [])  # 20%
        self.assertEqual(self._floor(self._done(5, 15)), [])  # 25%, exactly quota + tolerance
    def test_quota_needs_five_items(self):
        self.assertEqual(self._floor(self._done(0, 4)), [])

    def test_expedite_excluded_from_shares(self):
        exp = [item(200 + n, labels=("class:expedite",), state="closed", closed_ago=2) for n in range(5)]
        self.assertEqual(self._floor(exp + self._done(1, 4)), [])
        m = flow.metrics(exp + self._done(1, 3) + [item(300, labels=("class:defect",), state="closed", closed_ago=2)], NOW, flow.DEFAULTS)
        self.assertEqual(m["window_classed"], 5)
        self.assertEqual((m["intangible_share"], m["defect_share"], m["standard_share"]), (20.0, 20.0, 60.0))
        self.assertIsNone(flow.metrics(exp, NOW, flow.DEFAULTS)["intangible_share"])
        self.assertEqual(self._floor(exp + self._done(0, 4)), [])  # only 4 non-expedite items

    def test_quota_ignores_outside_window_and_not_completed(self):
        old = [item(n, labels=("class:standard",), state="closed", closed_ago=40) for n in range(5)]
        wontfix = [{**i, "state_reason": "not_planned"} for i in self._done(0, 5)]
        self.assertEqual(self._floor(old + wontfix), [])
        self.assertIsNone(flow.metrics(old, NOW, flow.DEFAULTS)["intangible_share"])

    def test_quota_from_profile(self):
        pol = flow.policy_from_profile(Profile("## Flow policy\n- Intangible quota: 40\n- Quota tolerance: 2\n"))
        self.assertEqual((pol["intangible_quota"], pol["quota_tolerance"]), (40, 2))
        self.assertEqual(self._floor(self._done(4, 6)), ["intangible is 40%, over its 20% quota: pull defect or standard next"])
        self.assertEqual(self._floor(self._done(4, 6), "## Flow policy\n- Intangible quota: 40\n"), [])
        r = self._floor(self._done(3, 7), "## Flow policy\n- Intangible quota: 40\n- Quota tolerance: 2\n")
        self.assertEqual(r, ["intangible is 30% of finished work by size, below its 40% quota: pull an intangible item next"])

    def test_render_class_share_row(self):
        items = self._done(1, 4)
        m = flow.metrics(items, NOW, flow.DEFAULTS)
        text = "\n".join(flow.render(m, items, flow.findings(items, m)))
        self.assertIn("| Class share of finished work (by size, expedite excluded) | intangible 20% (quota 20) / defect 0% / standard 80% of 5 items (5 of 5 finished items unsized, each weighs 1) |", text)

    def test_wip_over_cap_and_expedite_exception(self):
        four = [item(n) for n in range(1, 5)]
        self.assertTrue(any("4 items in Build, cap is 3" in f for f in run(four).findings))
        exp = [item(n) for n in range(1, 4)] + [item(5, labels=("stage:build", "class:expedite"))]
        self.assertEqual(run(exp).status, "PASS")
        self.assertTrue(any("more than one" in f for f in run(exp + [item(6, labels=("stage:build", "class:expedite"))]).findings))

    def test_idle_capacity_with_ready_item(self):
        r = run([item(1), item(7, labels=("stage:ready", "class:standard"))])
        self.assertTrue(any("Build has 1 of 3 slots in use while 1 items are ready" in f for f in r.findings))

    def test_idle_capacity_not_flagged_when_full_parked_blocked_or_empty(self):
        ready = item(7, labels=("stage:ready", "class:standard"))
        full = [item(n) for n in range(1, 4)]
        idle = lambda items, **kw: any("slots in use" in f for f in run(items, **kw).findings)
        self.assertFalse(idle(full + [ready]))
        self.assertFalse(idle([item(1), item(7, labels=("stage:ready", "class:standard", "parked"), texts=("Parked: later",))]))
        self.assertFalse(idle([item(1), item(7, labels=("stage:ready", "class:standard", "blocked:waiting-on-owner"))]))
        self.assertFalse(idle([item(1)]))
        self.assertTrue(idle(full[:2] + [ready], queue=0))
        self.assertFalse(idle(full[:2] + [ready], queue=20))  # long queue drops the cap to 2: the slots are full

    def test_adaptive_cap_tiers(self):
        pol = lambda prof="": flow.policy_from_profile(Profile(prof))
        cap = lambda q, w=None, prof="": flow.wip_cap(pol(prof), q, w)
        self.assertEqual(cap(0, [0.2]), 5)  # short
        self.assertEqual(cap(2), 5)  # no wait data: count alone
        self.assertEqual(cap(5), 3)  # medium by count
        self.assertEqual(cap(2, [3.0]), 3)  # medium by wait
        self.assertEqual(cap(16), 2)  # long by count
        self.assertEqual(cap(2, [0.5, 9.0]), 2)  # long by oldest wait
        self.assertEqual(cap(None), 3)  # count unknown
        self.assertEqual(cap(0, [0.2], "## Flow policy\n- WIP cap short: 6\n- Queue short below: 3\n"), 6)
        self.assertEqual(cap(3, None, "## Flow policy\n- Queue short below: 3\n"), 3)

    def test_runner_queue_lowers_cap_and_profile_overrides(self):
        three = [item(n) for n in range(1, 4)]
        self.assertTrue(any("cap is 2" in f for f in run(three, queue=20).findings))
        self.assertEqual(run(three, queue=5).status, "PASS")
        self.assertEqual(run(three, "## Flow policy\n- WIP cap: 4\n", queue=5).status, "PASS")  # old name overrides medium
        self.assertTrue(any("cap is 4" not in f and "cap is 2" in f for f in run(three, "## Flow policy\n- WIP cap: 4\n", queue=20).findings))
        exp = three + [item(5, labels=("stage:build", "class:expedite"))]
        self.assertEqual(run(exp, queue=5).status, "PASS")  # expedite +1


class SizeWeightTest(unittest.TestCase):
    def _mix(self, intangible_size):
        done = [item(n, labels=("class:standard",), state="closed", closed_ago=2, size=10) for n in range(4)]
        return done + [item(9, labels=("class:intangible",), state="closed", closed_ago=2, size=intangible_size)]

    def _share(self, items):
        return flow.metrics(items, NOW, flow.DEFAULTS)["intangible_share"]

    def test_weight_changes_result_vs_count(self):
        self.assertAlmostEqual(self._share(self._mix(10)), 20.0)  # equal sizes: same as count
        self.assertAlmostEqual(self._share(self._mix(1)), 100 / 41)
        self.assertTrue([f for f in run(self._mix(1)).findings if "by size, below" in f])  # 20% by count would pass
        self.assertEqual([f for f in run(self._mix(10)).findings if "intangible is" in f], [])

    def test_missing_size_counts_one(self):
        items = [{k: v for k, v in i.items() if k != "size"} for i in self._mix(1)]
        self.assertAlmostEqual(self._share(items), 20.0)

    def test_report_row_says_how_many_finished_items_are_unsized(self):
        def row(items):
            return next(ln for ln in flow.render(flow.metrics(items, NOW, flow.DEFAULTS), items, []) if "Class share" in ln)
        items = self._mix(10)
        self.assertNotIn("unsized", row(items))
        del items[0]["size"], items[1]["size"]
        self.assertIn("of 5 items (2 of 5 finished items unsized, each weighs 1) |", row(items))

    def test_size_weight_cap_and_floor(self):
        self.assertEqual(flow.size_weight(0, 0, 0, 1000), 1)
        self.assertEqual(flow.size_weight(5, 3, 2, 1000), 28)
        self.assertEqual(flow.size_weight(5000, 0, 9, 1000), 1000)

    def test_fetch_sizes_closed_classed_issues_from_closing_pr(self):
        def issue(n, labels, **kw):
            return {"number": n, "state": "closed", "state_reason": "completed", "labels": [{"name": x} for x in labels],
                    "created_at": at(5), "closed_at": at(2), "body": "", **kw}
        closing = issue(100, [], title="t", body="Fixes #1 and closes #3", pull_request={"merged_at": at(2)})
        calls = []

        def pages(path):
            return [issue(1, ["class:standard"]), issue(2, ["class:standard"]), issue(3, ["stage:deliver"]), closing] if path.startswith("issues?state=closed") else []

        def get(path):
            calls.append(path)
            if path == "pulls/100":
                return {"additions": 30, "deletions": 20, "changed_files": 4}
            return {"total_count": 0}
        data = flow.fetch(PathForge(pages, get), NOW)
        sizes = {i["number"]: i.get("size") for i in data["items"]}
        self.assertEqual(sizes, {1: 90, 2: None, 3: None})
        self.assertEqual([c for c in calls if c.startswith("pulls/")], ["pulls/100"])
        self.assertEqual(flow.fetch(PathForge(pages, get), NOW, size_cap=50)["items"][0]["size"], 50)

        def broken(path):
            if path.startswith("pulls/"):
                raise OSError("boom")
            return {"total_count": 0}
        self.assertNotIn("size", flow.fetch(PathForge(pages, broken), NOW)["items"][0])


class SizeLookupCostTest(unittest.TestCase):
    def fetch(self, count, additions=5, get_error=None):
        """`count` finished issues, #1 closed longest ago; issue n is closed by PR 1000+n. Returns (sizes, calls)."""
        def closed(n, **kw):
            return {"number": n, "state": "closed", "state_reason": "completed", "labels": [{"name": "class:standard"}],
                    "created_at": at(50), "closed_at": at(40 - n / 10), "body": "", **kw}
        raw = [closed(n) for n in range(1, count + 1)]
        raw += [closed(1000 + n, title="t", body=f"Fixes #{n}", pull_request={"merged_at": at(2)}) for n in range(1, count + 1)]
        calls = []

        def pages(path):
            if path.endswith("/files"):
                calls.append(path)
                return []
            return raw if path.startswith("issues?state=closed") else []

        def get(path):
            if not path.startswith("pulls/"):
                return {"total_count": 0}
            calls.append(path)
            if get_error:
                raise get_error
            return {"additions": additions, "deletions": 0, "changed_files": 0}
        data = flow.fetch(PathForge(pages, get), NOW)
        return {i["number"]: i.get("size") for i in data["items"]}, calls

    def test_only_the_newest_closed_issues_are_looked_up(self):
        sizes, calls = self.fetch(flow.SIZE_LOOKUPS + 2)
        self.assertEqual([n for n, s in sizes.items() if s is None], [1, 2])
        self.assertEqual(len(calls), 2 * flow.SIZE_LOOKUPS)

    def test_no_files_call_at_the_size_cap(self):
        sizes, calls = self.fetch(1, additions=flow.DEFAULTS["size_cap"])
        self.assertEqual((sizes, calls), ({1: flow.DEFAULTS["size_cap"]}, ["pulls/1001"]))

    def test_failed_lookups_warn_once(self):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            sizes, _ = self.fetch(2, get_error=OSError("boom"))
        self.assertEqual(sizes, {1: None, 2: None})
        self.assertEqual(err.getvalue(), "::warning::2 PR size lookups failed, first PR 1002: boom\n")


class ComplexityBandTest(unittest.TestCase):
    def test_complexity_and_weight(self):
        self.assertEqual(flow.complexity([]), 1)
        self.assertEqual(flow.complexity(["a/b/x", "a/b/y", "a/c/z", "top.md"]), 3)
        self.assertEqual(flow.complexity(["toolkit/x.py"]), 6)  # one area plus 5 for the protected path
        self.assertEqual(flow.size_weight(5, 3, 2, 1000, ["a/b/x", "c/d/y"]), 48)  # 8 + 20 + 20
        self.assertEqual(flow.size_weight(5, 3, 2, 1000, ["toolkit/x.py"]), 128)
        self.assertEqual(flow.size_weight(5, 3, 2, 30, ["a/b/x", "c/d/y"]), 30)

    def test_fetch_uses_files_and_falls_back(self):
        closed = {"number": 1, "state": "closed", "state_reason": "completed", "labels": [{"name": "class:standard"}],
                  "created_at": at(5), "closed_at": at(2), "body": ""}
        pr_ = {"number": 100, "state": "closed", "title": "t", "body": "Fixes #1", "labels": [], "created_at": at(5),
               "closed_at": at(2), "pull_request": {"merged_at": at(2)}}

        def pages(path):
            if path.startswith("issues?state=closed"):
                return [closed, pr_]
            return [{"filename": "a/b/x"}, {"filename": "c/d/y"}] if path == "pulls/100/files" else []
        get = lambda path: {"additions": 5, "deletions": 3, "changed_files": 2, "total_count": 0}
        self.assertEqual(flow.fetch(PathForge(pages, get), NOW)["items"][0]["size"], 48)

        def no_files(path):
            if path.endswith("/files"):
                raise OSError("boom")
            return pages(path)
        self.assertEqual(flow.fetch(PathForge(no_files, get), NOW)["items"][0]["size"], 28)

    def _done(self, weights):
        return [item(n, labels=("class:standard",), state="closed", closed_ago=2, size=w) for n, w in enumerate(weights)]

    def test_band_counts_and_render(self):
        r = flow.metrics(self._done([10] * 8 + [1, 100]), NOW, flow.DEFAULTS)
        self.assertEqual((r["band"], r["small_items"], r["large_items"], r["weighted"]), ((10, 10), 1, 1, 10))
        self.assertTrue(any("1 of 10 / 1 of 10" in ln for ln in flow.render(r, [], [])))

    def test_no_band_under_eight(self):
        items = self._done([1, 1, 1, 1, 1, 1, 1000])
        m = flow.metrics(items, NOW, flow.DEFAULTS)
        self.assertIsNone(m["band"])
        self.assertEqual([f for f in flow.findings(items, m) if "weight band" in f], [])
        self.assertTrue(any("n/a (needs 8" in ln for ln in flow.render(m, [], [])))

    def _hist(self, recent, older=tuple(range(20, 50))):
        old = [item(100 + n, labels=("class:standard",), state="closed", closed_ago=60, size=w) for n, w in enumerate(older)]
        return old + [item(n, labels=("class:standard",), state="closed", closed_ago=2, size=w) for n, w in enumerate(recent)]

    def _band(self, items):
        m = flow.metrics(items, NOW, flow.DEFAULTS)
        return m, [x for x in flow.findings(items, m) if "weight band" in x]

    def test_breach_small_recent_against_history(self):
        items = self._hist([1, 1, 1, 1])
        m, f = self._band(items)
        self.assertEqual((m["weighted"], m["small_items"], m["large_items"]), (4, 4, 0))
        self.assertEqual(len(f), 1)
        self.assertIn("bundle related small items into one PR", f[0])

    def test_breach_large_recent_against_history(self):
        _, f = self._band(self._hist([500, 500, 500]))
        self.assertEqual(len(f), 1)
        self.assertIn("split", f[0])

    def test_mixed_recent_no_breach(self):
        m, f = self._band(self._hist([1, 30, 40, 45]))
        self.assertEqual((m["small_items"], m["large_items"]), (1, 0))
        self.assertEqual(f, [])


class RightSizeTest(unittest.TestCase):
    PRS = [pr(2)] * 4 + [pr(6)]  # p85 = 6 days

    def _split(self, items, prs=None):
        return [f for f in run(items, prs=self.PRS if prs is None else prs).findings if "split it" in f]

    def test_flags_over_p85(self):
        self.assertEqual(self._split([item(7, age=10, texts=("",))]),
                         ["#7 has run 10 days, over the PR cycle-time p85 of 6.0 days: split it into smaller items"])
        self.assertEqual(self._split([item(7, age=10, labels=("stage:validate", "class:standard"), events=[
            {"label": "stage:build", "action": "labeled", "at": at(10)}])]), self._split([item(7, age=10)]))

    def test_guards(self):
        self.assertEqual(self._split([item(7, age=5)]), [])  # under p85
        self.assertEqual(self._split([item(7, age=10)], prs=self.PRS[:4]), [])  # fewer than 5 merged PRs
        self.assertEqual(self._split([item(7, age=10)], prs=[]), [])  # no p85
        self.assertEqual(self._split([item(7, age=10, labels=("stage:build", "class:standard", "parked"), texts=("Parked: x",))]), [])
        self.assertEqual(self._split([item(7, age=10, labels=("stage:ready", "class:standard"))]), [])  # not in flight

    def test_split_min_age_floor(self):
        tiny = [pr(0.2)] * 5  # p85 = 0.2 days
        self.assertEqual(self._split([item(7, age=0.5)], prs=tiny), [])  # hours old: no flag
        self.assertEqual(len(self._split([item(7, age=2)], prs=tiny)), 1)
        self.assertEqual(flow.DEFAULTS["split_min_age"], 1)

    def test_split_min_age_from_profile(self):
        tiny = [pr(0.2)] * 5
        r = run([item(7, age=0.5)], "## Flow policy\n- Split min age: 0.25 days\n", prs=tiny)
        self.assertEqual(len([f for f in r.findings if "split it" in f]), 1)
        r = run([item(7, age=2)], "## Flow policy\n- Split min age: 3\n", prs=tiny)
        self.assertEqual([f for f in r.findings if "split it" in f], [])

    def test_not_double_reported_when_over_target_age(self):
        r = run([item(7, age=20)], prs=self.PRS).findings
        self.assertEqual(len([f for f in r if "#7" in f]), 1)
        self.assertIn("days old, over its 14 days", r[0])


class DefaultClassTest(unittest.TestCase):
    def test_rule_order(self):
        d = flow.default_class
        self.assertEqual(d(["class:defect", "bug"]), "defect")
        self.assertEqual(d(["class:intangible", "bug"]), "intangible")
        self.assertEqual(d(["bug"]), "defect")
        self.assertEqual(d([]), "standard")
        self.assertEqual(d([], "intangible"), "intangible")
        self.assertEqual(d(["class:standard", "class:defect", "bug"]), "defect")  # two class labels: rules apply

    def test_area_labels_are_not_read(self):
        for a in ("factory", "ci", "platform", "devsecops", "security"):
            self.assertEqual(flow.default_class([f"area:{a}"]), "standard")
            self.assertEqual(flow.default_class([f"area:{a}", "bug"]), "defect")

    def test_defaults_used_in_shares(self):
        its = [item(1, labels=("class:intangible",), state="closed", closed_ago=2), item(2, labels=("bug",), state="closed", closed_ago=2),
               item(3, labels=(), state="closed", closed_ago=2), item(4, labels=("class:expedite",), state="closed", closed_ago=2)]
        m = flow.metrics(its, NOW, flow.DEFAULTS)
        self.assertEqual(m["window_classed"], 3)
        self.assertEqual(m["intangible_share"], 100 / 3)
        pol = {**flow.DEFAULTS, "default_class": "intangible"}
        m = flow.metrics(its, NOW, pol)
        self.assertAlmostEqual(m["intangible_share"], 200 / 3)

    def test_open_unlabelled_ready_still_flagged(self):
        self.assertTrue(any("no class label" in f for f in run([item(9, labels=("stage:ready",))]).findings))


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
        data = flow.fetch(PathForge(pages, lambda p: {"total_count": 4, "workflow_runs": [{"created_at": at(0)}]}), NOW)
        self.assertEqual(data["runner_queue"], 4)
        self.assertEqual(len(data["queue_waits"]), 1)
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
        flow.fetch(PathForge(pages, lambda p: {"total_count": 0}), NOW)
        self.assertEqual(sorted(c for c in calls if c.startswith("issues/")),
                         ["issues/1/events", "issues/3/comments", "issues/3/events", "issues/4/comments", "issues/4/events",
                          "issues/6/events"])


class FlowReportPermissionTest(unittest.TestCase):
    def test_job_may_comment_on_pull_requests(self):
        # the owner-wait notice on a PR is refused (403) with pull-requests: read, even with issues: write
        root = pathlib.Path(__file__).resolve().parents[2]
        for path in (".github/workflows/chore-flow-report.yml", "docs/flow-report/flow-report.yml.example"):
            with self.subTest(path):
                job = rules.load_workflow((root / path).read_text(encoding="utf-8"))["jobs"]["flow-report"]
                self.assertEqual(job["permissions"]["pull-requests"], "write")


if __name__ == "__main__":
    unittest.main()
