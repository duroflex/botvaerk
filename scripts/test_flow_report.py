"""Tests for flow_report.py. Run: python3 -m unittest discover -s scripts"""
import contextlib
import datetime
import http.client
import io
import json
import os
import sys
import tempfile
import unittest
import unittest.mock
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import flow_report as fr  # noqa: E402
from botvaerk_forge import reader  # noqa: E402  (toolkit/ is on the path once flow_report is imported)
from botvaerk_forge.fake import FakeForge  # noqa: E402
from tests.flow_forge import PathForge  # noqa: E402

OWNERS = {"dad"}


def issue(n, labels=(), state="open", reason=None, type_="Task", assignees=("dad",), body=""):
    return {"number": n, "state": state, "state_reason": reason, "type": {"name": type_} if type_ else None,
            "labels": [{"name": l} for l in labels], "assignees": [{"login": a} for a in assignees],
            "body": body, "created_at": "2026-12-03T00:00:00Z"}


def c(body, login="x"):
    return {"id": 1, "body": body, "user": {"login": login}, "author_association": "MEMBER"}


class Api(PathForge):
    """The report's forge, from a fake with `paginate(path, stop)`, `_call("GET", path)` and `comment(number, body)`."""

    def __init__(self, repo="o/r"):
        super().__init__(lambda p: self.paginate(p), lambda p: self._call("GET", p), repo,
                         on_comment=lambda n, body: self.comment(n, body))

    def paginate(self, path, stop=None):
        return self._call("GET", path)

    def recent_closed_prs(self, stop=None, max_pages=None):
        return self.paginate("pulls?state=closed", stop)


def skipped(rows, role, what):
    r = next(r for r in rows if r["role"] == role and r["what"] == what)
    return r["skipped"], r["of"]


class Analyse(unittest.TestCase):
    def test_per_role_skips(self):
        good = issue(1, ["stage:validate", "area:x"], body="## Problem & Premise Brief\n## Spec\nAcceptance criteria\n## Test plan")
        mention = issue(3, ["stage:validate", "area:x"], body="TODO: write the test plan and a QA report, run self-check later")
        bad = issue(2, ["stage:build"], type_=None, assignees=(), body="just an idea")
        cs = {1: [c("Self-check: done"), c("QA by: thread B\nQA report", "qa"),
                  c("### Gate: Build → Validate  (#1)\nVerdict: PASS\n", "qa")]}
        rows = fr.analyse([good, bad, mention], cs, OWNERS)
        self.assertEqual(skipped(rows, "Discovery", "Problem & Premise Brief"), ([2, 3], 3))
        self.assertEqual(skipped(rows, "Spec", "spec"), ([2, 3], 3))
        self.assertEqual(skipped(rows, "Test plan", "test plan"), ([2, 3], 3))
        self.assertEqual(skipped(rows, "Gate owner", "gate into Build (PASS or owner WAIVED)"), ([2, 3], 3))
        self.assertEqual(skipped(rows, "Reviewer", "`Self-check:` stamp"), ([3], 2))
        self.assertEqual(skipped(rows, "QA", "QA report (`QA by:` line)"), ([3], 2))
        self.assertEqual(skipped(rows, "Metadata", "GitHub Type"), ([2], 3))
        self.assertEqual(skipped(rows, "Metadata", "assignee"), ([2], 3))
        self.assertNotIn("area: label", [r["what"] for r in rows])

    def test_letter_suffix_id_counts_as_acceptance_criteria(self):
        rows = fr.analyse([issue(1, ["stage:build", "area:x"], body="- AC1b: it works")], {}, OWNERS)
        self.assertEqual(skipped(rows, "Spec", "acceptance criteria"), ([], 1))

    def test_new_issues_not_counted_for_later_roles(self):
        rows = fr.analyse([issue(1, ["stage:new", "area:x"])], {}, OWNERS)
        self.assertEqual(skipped(rows, "Spec", "spec"), ([], 0))
        self.assertEqual(skipped(rows, "QA", "QA report (`QA by:` line)"), ([], 0))

    def test_stub_and_waiver_rules(self):
        i = issue(1, ["stage:validate", "area:x"])
        stub = c(fr.STUB_MARK + "\n### Gate: Build → Validate\nVerdict: PASS\n", "bot")
        rows = fr.analyse([i], {1: [stub]}, OWNERS)
        self.assertEqual(skipped(rows, "QA", "gate into Validate (PASS or owner WAIVED)"), ([1], 1))
        waived = c("### Gate: Build → Validate\nVerdict: WAIVED\n", "qa")
        self.assertEqual(skipped(fr.analyse([i], {1: [waived]}, OWNERS), "QA", "gate into Validate (PASS or owner WAIVED)"), ([1], 1))
        waived["user"]["login"] = "dad"
        self.assertEqual(skipped(fr.analyse([i], {1: [waived]}, OWNERS), "QA", "gate into Validate (PASS or owner WAIVED)"), ([], 1))

    def test_closed_below_min_stage(self):
        i = issue(1, ["stage:build", "area:x"], state="closed", reason="completed")
        what = "closed below minimum stage without a passing latest gate"
        self.assertEqual(skipped(fr.analyse([i], {}, OWNERS), "Flow manager", what), ([1], 1))
        self.assertEqual(skipped(fr.analyse([i], {1: [c("### Gate: Validate → Deliver\nVerdict: PASS\n")]}, OWNERS), "Flow manager", what), ([], 1))
        self.assertEqual(skipped(fr.analyse([i], {}, OWNERS, "build"), "Flow manager", what), ([], 1))


class FlowDefaultClassEnv(unittest.TestCase):
    def _policy(self, env):
        from botvaerk_checks.lib import flow
        seen = {}
        forge = unittest.mock.Mock(**{"file_text.return_value": None})
        real = flow.metrics

        def spy(items, now, policy, *a):
            seen.update(policy)
            return real(items, now, policy, *a)
        with unittest.mock.patch.dict(os.environ, env), unittest.mock.patch.object(flow, "metrics", spy), \
                unittest.mock.patch.object(flow, "fetch", return_value={"items": [], "prs": [], "runner_queue": None, "waiting": []}):
            fr.flow_data(forge, datetime.datetime(2026, 12, 14, tzinfo=datetime.timezone.utc))
        return seen["default_class"]

    def test_env_validated(self):
        self.assertEqual(self._policy({"FLOW_DEFAULT_CLASS": "intangible"}), "intangible")
        self.assertEqual(self._policy({"FLOW_DEFAULT_CLASS": "bogus"}), "standard")
        self.assertEqual(self._policy({"FLOW_DEFAULT_CLASS": ""}), "standard")


class GateRules(unittest.TestCase):
    def gates(self, *bodies, login="qa"):
        return fr.gate_events([c(b, login) for b in bodies], OWNERS)

    def test_earlier_gate_does_not_close(self):
        g = self.gates("### Gate: Ready → Build\nVerdict: PASS\n")
        self.assertFalse(fr.close_ok(g, "deliver"))
        self.assertTrue(fr.passed(g, "build"))
        self.assertFalse(fr.passed(g, "validate"))

    def test_later_fail_cancels_pass(self):
        g = self.gates("### Gate: Validate → Deliver\nVerdict: PASS\n", "### Gate: Validate → Deliver\nVerdict: FAIL\n")
        self.assertFalse(fr.close_ok(g, "deliver"))
        self.assertFalse(fr.passed(g, "validate"))

    def test_template_line_outsider_bold_and_concerns(self):
        self.assertEqual(self.gates("### Gate: Validate → Deliver\nVerdict: PASS | CONCERNS | FAIL | WAIVED\n"), [])
        out = c("### Gate: Validate → Deliver\nVerdict: PASS\n", "mallory")
        out["author_association"] = "NONE"
        self.assertEqual(fr.gate_events([out], OWNERS), [])
        self.assertEqual(self.gates("### Gate: Validate → Deliver\n**Verdict:** CONCERNS\n"), [("deliver", "CONCERNS")])
        self.assertTrue(fr.close_ok([("deliver", "CONCERNS")], "deliver"))
        self.assertEqual(self.gates("### Gate: A → Build\nVerdict: WAIVED\n", login="Dad"), [("build", "WAIVED")])

    def test_fenced_gate_ignored(self):
        self.assertEqual(self.gates("```\n### Gate: Validate → Deliver\nVerdict: PASS\n```"), [])

    def test_waiver_label_latest_event(self):
        ev = lambda *x: [{"event": e, "label": {"name": "gate:waived"}, "actor": {"login": a}} for e, a in x]
        self.assertTrue(fr.waiver_by_owner(ev(("labeled", "dad")), OWNERS))
        self.assertFalse(fr.waiver_by_owner(ev(("labeled", "dad"), ("unlabeled", "dad")), OWNERS))
        self.assertFalse(fr.waiver_by_owner(ev(("labeled", "bot")), OWNERS))

    def test_closed_build_issue_counts_for_qa(self):
        i = issue(1, ["stage:build", "area:x"], state="closed", reason="completed")
        rows = fr.analyse([i], {}, OWNERS)
        self.assertEqual(skipped(rows, "QA", "QA report (`QA by:` line)"), ([1], 1))


class Render(unittest.TestCase):
    def test_report_has_marker_week_and_rows(self):
        issues = [issue(n, ["stage:build"], type_=None) for n in range(1, 15)]
        rows = fr.analyse(issues, {}, OWNERS)
        text = fr.render(rows, issues, datetime.date(2026, 12, 10))
        self.assertIn("## Flow report 2026-W50", text)
        self.assertIn("| Metadata | GitHub Type | 14 | 14 |", text)
        self.assertIn("+4 more", text)
        self.assertIn("Biggest gap", text)

    def test_no_gaps_message(self):
        rows = fr.analyse([], {}, OWNERS)
        self.assertIn("No gaps found", fr.render(rows, [], datetime.date(2026, 12, 10)))


NOW = datetime.datetime(2026, 12, 10, 15, 30, tzinfo=datetime.timezone.utc)


class NetLines(unittest.TestCase):
    PRS = [{"additions": 30, "deletions": 120}, {"additions": 10, "deletions": 0}]

    def test_net_lines(self):
        self.assertEqual(fr.net_lines(self.PRS), (40, 120, 2))
        self.assertEqual(fr.net_lines([]), (0, 0, 0))

    def test_render_shows_net_lines(self):
        text = fr.render(fr.analyse([], {}, OWNERS), [], datetime.date(2026, 12, 10), self.PRS)
        self.assertIn("2 PRs merged in the last 7 days: **-80** (40 added, 120 removed)", text)
        self.assertNotIn("Net lines", fr.render(fr.analyse([], {}, OWNERS), [], datetime.date(2026, 12, 10)))

    def test_merged_prs_keeps_only_last_week(self):
        class A(Api):
            def paginate(self, path, stop=None):
                return [{"number": 1, "merged_at": "2026-12-09T10:00:00Z"}, {"number": 2, "merged_at": None},
                        {"number": 3, "merged_at": "2026-11-01T10:00:00Z"}]

            def _call(self, method, path):
                return {"number": int(path.rsplit("/", 1)[1]), "additions": 1, "deletions": 2}
        got = fr.merged_prs(A(), NOW)
        self.assertEqual([p["number"] for p in got], [1])

    def test_window_is_rolling_seven_times_24_hours(self):
        class A(Api):
            def paginate(self, path, stop=None):  # since = 2026-12-03T15:30:00Z, strictly after
                return [{"number": 1, "merged_at": "2026-12-10T00:00:00Z"}, {"number": 2, "merged_at": "2026-12-03T15:30:01Z"},
                        {"number": 3, "merged_at": "2026-12-03T15:30:00Z"}, {"number": 4, "merged_at": "2026-12-03T10:00:00Z"}]

            def _call(self, method, path):
                return {"number": int(path.rsplit("/", 1)[1])}
        self.assertEqual([p["number"] for p in fr.merged_prs(A(), NOW)], [1, 2])

    def test_network_errors_omit_the_line(self):
        for exc in (urllib.error.URLError("down"), TimeoutError("slow")):
            class A(Api):
                def paginate(self, path, stop=None):
                    raise exc
            self.assertIsNone(fr.merged_prs(A(), NOW))

    def test_missing_or_none_counts_are_zero(self):
        self.assertEqual(fr.net_lines([{"additions": None, "deletions": 5}, {"number": 2}, {"additions": 3, "deletions": None}]), (3, 5, 3))

    def test_http_error_omits_the_line_but_report_renders(self):
        class A(Api):
            def paginate(self, path, stop=None):
                raise urllib.error.HTTPError("u", 403, "Forbidden", {}, None)
        self.assertIsNone(fr.merged_prs(A(), NOW))
        text = fr.render(fr.analyse([], {}, OWNERS), [], datetime.date(2026, 12, 10), None)
        self.assertNotIn("Net lines", text)
        self.assertIn("Flow report 2026-W50", text)

        class B(A):
            def paginate(self, path, stop=None):
                return [{"number": 1, "merged_at": "2026-12-09T10:00:00Z"}]

            def _call(self, method, path):
                raise urllib.error.HTTPError("u", 403, "Forbidden", {}, None)
        self.assertIsNone(fr.merged_prs(B(), NOW))

    def test_paginate_stops_once_prs_are_older_than_the_window(self):
        recent = {"number": 1, "updated_at": "2026-12-09T00:00:00Z", "merged_at": "2026-12-09T00:00:00Z"}
        old = {"number": 2, "updated_at": "2026-12-02T00:00:00Z", "merged_at": None}
        pages = {1: [recent] * 99 + [old], 2: [recent] * 100}
        fetched = []

        def get(path):
            if "/pulls?" in path:
                fetched.append(path)
                return pages[int(path.rsplit("=", 1)[1])]
            return {"number": 1, "additions": 1, "deletions": 1}
        got = fr.merged_prs(reader("o/r", get), NOW)
        self.assertEqual(len(fetched), 1)  # page 2 is never asked for
        self.assertEqual(len(got), 99)


class FlowDataOwners(unittest.TestCase):
    PR_WAIT = {"number": 7, "kind": "pr", "since": "2026-12-13T00:00:00Z"}

    def _run(self, env):
        from botvaerk_checks.lib import flow
        seen = {}

        def fetch(forge, now, size_cap, owners):
            seen["owners"] = owners
            return {"items": [], "prs": [], "runner_queue": None, "waiting": [self.PR_WAIT]}
        forge = unittest.mock.Mock(**{"file_text.return_value": None})
        with unittest.mock.patch.dict(os.environ, env, clear=False), unittest.mock.patch.object(flow, "fetch", fetch):
            for k in ("STAGE_BOT_OWNERS", "GITHUB_REPOSITORY"):
                if k not in env:
                    os.environ.pop(k, None)
            m, found, _ = fr.flow_data(forge, datetime.datetime(2026, 12, 14, tzinfo=datetime.timezone.utc))
        return seen["owners"], found

    def test_owners_reach_fetch_and_wait_is_a_finding(self):
        owners, found = self._run({"STAGE_BOT_OWNERS": "Dad, Mom"})
        self.assertEqual(sorted(owners), ["dad", "mom"])
        self.assertTrue(any("PR #7 waits on the owner for over 2 hours" in f for f in found), found)

    def test_owners_fall_back_to_repo_owner(self):
        owners, _ = self._run({"GITHUB_REPOSITORY": "Acme/app"})
        self.assertEqual(list(owners), ["acme"])


class FlowSection(unittest.TestCase):
    class A(Api):
        """Fake API: one open Build issue without a class label, no profile file."""
        def paginate(self, path, stop=None):
            if path == "issues?state=open":
                return [{"number": 1, "state": "open", "title": "t", "body": "", "labels": [{"name": "stage:build"}], "assignees": [],
                         "created_at": "2026-12-08T00:00:00Z", "closed_at": None}]
            return []

        def _call(self, method, path, data=None):
            if path.startswith("contents/"):
                raise urllib.error.HTTPError(path, 404, "nf", {}, None)
            return {"total_count": 0}

    def test_render_embeds_repeat_rate(self):
        text = fr.render(fr.analyse([], {}, OWNERS), [], datetime.date(2026, 12, 10), misses="Repeat rate: 50% (1 repeats of 2 recorded misses)")
        self.assertIn("Learning (ADR 0165): Repeat rate: 50%", text)

    def test_section_lists_breach_and_render_embeds_it(self):
        lines = fr.flow_section(self.A(), NOW)
        text = "\n".join(lines)
        self.assertIn("Flow metrics", text)
        self.assertIn("#1 has no class label", text)
        report = fr.render(fr.analyse([], {}, OWNERS), [], datetime.date(2026, 12, 10), flow=lines)
        self.assertIn("PR cycle time p50", report)

    def test_api_error_omits_section(self):
        class B(self.A):
            def paginate(self, path, stop=None):
                raise urllib.error.URLError("down")
        self.assertIsNone(fr.flow_section(B(), NOW))


class Changes(unittest.TestCase):
    M = {"waiting_on_owner": 0, "wip_build": 4, "wip_cap": 3, "waiting_over": [], "policy": {"owner_wait_hours": 2}}

    def keys(self, found, **m):
        return fr.breach_keys(found, {**self.M, **m})

    def test_age_growth_is_not_a_change(self):
        a = self.keys(["#5 (standard) is 12 days old, over its 10 days: finish it"])
        b = self.keys(["#5 (standard) is 13 days old, over its 10 days: finish it"])
        self.assertEqual(a, b)

    def test_waiting_on_owner_is_no_count_breach(self):
        self.assertEqual(self.keys([], waiting_on_owner=2), [])

    def test_owner_wait_breach_key_has_no_age(self):
        f = "PR #7 waits on the owner for over 2 hours: review it, or tell the owner why it is not ready"
        self.assertEqual(self.keys([f], waiting_on_owner=1), [f])

    def test_new_item_changes_the_set(self):
        a = self.keys(["#1 has no class label: x"])
        b = self.keys(["#1 has no class label: x", "#2 has no class label: x"])
        self.assertNotEqual(a, b)

    def test_order_does_not_matter(self):
        self.assertEqual(self.keys(["a", "b"]), self.keys(["b", "a"]))

    def test_every_run_writes_the_breaches_or_clear_to_the_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "summary.md")
            with unittest.mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": path}):
                for found in (["#1 has no class label: x"], ["#1 has no class label: x"], []):
                    with unittest.mock.patch.object(fr, "flow_data", return_value=(self.M, found, [])):
                        self.assertEqual(fr.run_changes(unittest.mock.Mock(repo="o/r"), NOW), 0)
            with open(path, encoding="utf-8") as f:
                text = f.read()
        self.assertEqual(text.count("## Flow: 1 breach\n\n- #1 has no class label: x\n"), 2)
        self.assertIn("## Flow: clear", text)

    def test_without_a_summary_file_the_report_is_printed(self):
        out = io.StringIO()
        with unittest.mock.patch.dict(os.environ, {}), contextlib.redirect_stdout(out):
            os.environ.pop("GITHUB_STEP_SUMMARY", None)
            fr.publish("report")
        self.assertEqual(out.getvalue(), "report\n")

    def test_mode_must_be_known(self):
        with unittest.mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "tok", "FLOW_REPORT_MODE": "weekly"}):
            self.assertEqual(fr.main(), 2)

    def test_full_mode_passes_seven_day_since(self):
        env = {"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "tok", "FLOW_REPORT_MODE": "full"}
        today = datetime.datetime.now(datetime.timezone.utc).date()
        seen = []
        with unittest.mock.patch.dict(os.environ, env), \
                unittest.mock.patch.object(fr, "stage_owners", return_value=OWNERS), \
                unittest.mock.patch.object(fr, "merged_prs", return_value=[]), \
                unittest.mock.patch.object(fr, "flow_section", return_value=""), \
                unittest.mock.patch.object(fr, "publish"), \
                unittest.mock.patch.object(fr, "open_forge", return_value=FakeForge()), \
                unittest.mock.patch.object(fr.learning_ledger, "repeat_rate_line", side_effect=lambda since=None: seen.append(since) or "x"):
            self.assertEqual(fr.main(), 0)
        self.assertEqual(seen, [(today - datetime.timedelta(days=7)).isoformat()])

    def test_full_mode_reads_misses_from_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = os.path.join(tmp, "own.jsonl")
            today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
            with open(log, "w", encoding="utf-8") as f:
                f.write(json.dumps({"date": today, "id": "a", "trigger": "ci-red", "class": "check", "repeat": True}) + "\n")
            env = {"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "tok", "FLOW_REPORT_MODE": "full", "LEARNING_MISSES": log}
            bodies = []
            with unittest.mock.patch.dict(os.environ, env), \
                    unittest.mock.patch.object(fr, "stage_owners", return_value=OWNERS), \
                    unittest.mock.patch.object(fr, "merged_prs", return_value=[]), \
                    unittest.mock.patch.object(fr, "flow_section", return_value=""), \
                    unittest.mock.patch.object(fr, "publish", side_effect=bodies.append), \
                    unittest.mock.patch.object(fr, "open_forge", return_value=FakeForge()):
                self.assertEqual(fr.main(), 0)
        self.assertIn("Repeat rate: 100% (1 repeats of 1 recorded misses)", bodies[0])


class ChangeWaits(unittest.TestCase):
    PR = {"number": 5, "created_at": "2026-12-09T10:00:00Z", "merged_at": "2026-12-09T11:00:00Z", "head": {"sha": "abc"}}
    COMMITS = [{"commit": {"author": {"date": d}}} for d in ("2026-12-09T09:50:00Z", "2026-12-09T09:30:00Z")]

    @staticmethod
    def report(at, verdict="PASS", association="OWNER"):
        return {"body": f"### QA report\nOverall: {verdict}\n", "created_at": at, "author_association": association}

    @staticmethod
    def ready(at, event="labeled"):
        return {"event": event, "label": {"name": "merge:ready"}, "created_at": at}

    def measure(self, comments, events, pr=None, commits=None):
        from botvaerk_checks.lib import waits
        return waits.phases(pr or self.PR, self.COMMITS if commits is None else commits, events, comments)

    def test_phases_in_order_without_overlap(self):
        got = self.measure([self.report("2026-12-09T10:10:00Z", "FAIL"), self.report("2026-12-09T10:30:00Z"),
                            self.report("2026-12-09T10:59:00Z", association="NONE")],
                           [self.ready("2026-12-09T10:20:00Z"), self.ready("2026-12-09T10:25:00Z", "unlabeled"),
                            self.ready("2026-12-09T10:45:00Z")])
        self.assertEqual(got, {"build": 30, "review": 30, "hand-over": 15, "merge": 15, "qa_rounds": 2})

    def test_missing_or_negative_is_none(self):
        got = self.measure([self.report("2026-12-09T10:30:00Z", "FAIL")], [], commits=[])
        self.assertEqual(got, {"build": None, "review": None, "hand-over": None, "merge": None, "qa_rounds": 1})
        early = self.measure([self.report("2026-12-09T10:30:00Z")], [self.ready("2026-12-09T10:20:00Z")])
        self.assertEqual((early["hand-over"], early["merge"]), (None, 40))
        before = self.measure([self.report("2026-12-09T09:55:00Z")], [self.ready("2026-12-09T10:20:00Z")])
        self.assertEqual((before["review"], before["hand-over"]), (None, None))

    def test_check_minutes_count_only_the_required_checks(self):
        from botvaerk_checks.lib import waits
        run = lambda name, a, b: {"name": name, "started_at": a and f"2026-12-09T10:{a}:00Z", "completed_at": b and f"2026-12-09T10:{b}:00Z"}
        runs = [run("repo checks", "01", "04"), run("gitleaks", "00", "01"), run("gate / merge-gate", "00", "50")]
        self.assertEqual(waits.check_minutes(runs), 4)
        self.assertIsNone(waits.check_minutes(runs + [run("repo checks", "05", None)]))
        self.assertIsNone(waits.check_minutes([run("other", "00", "01")]))

    def test_idle_time_before_a_rerun_does_not_count(self):
        from botvaerk_checks.lib import waits
        run = lambda a, b: {"name": "repo checks", "started_at": f"2026-12-09T{a}:00Z", "completed_at": f"2026-12-09T{b}:00Z"}
        self.assertEqual(waits.check_minutes([run("12:00", "12:02"), run("10:00", "10:03"), run("10:01", "10:02")]), 5)

    def test_table_has_median_p85_and_the_largest_phase(self):
        from botvaerk_checks.lib import waits
        rows = [{"build": b, "review": r, "hand-over": None, "merge": 1} for b, r in ((1, 10), (2, 20), (9, 60))]
        text = "\n".join(waits.render_table(rows))
        self.assertIn("3 PRs merged", text)
        self.assertIn("| build | 2.0 | 9.0 | 3 |", text)
        self.assertIn("| review | 20.0 | 60.0 | 3 |", text)
        self.assertIn("| hand-over | n/a | n/a | 0 |", text)
        self.assertIn("largest median wait is in **review**", text)
        self.assertEqual(waits.render_table([]), [])

    class A(Api):
        def __init__(self, test, error=None):
            super().__init__()
            self.test, self.error, self.methods = test, error, set()

        def _call(self, method, path, data=None):
            self.methods.add(method)
            if self.error:
                raise self.error
            t = self.test
            if path == "pulls/5":
                return t.PR
            if path.startswith("commits/abc/check-runs"):
                return {"check_runs": []}
            if path.startswith("pulls/5/commits"):
                return t.COMMITS
            if path.startswith("issues/5/events"):
                return [t.ready("2026-12-09T10:45:00Z")]
            assert path.startswith("issues/5/comments"), path
            return [t.report("2026-12-09T10:30:00Z")]

    def run_main(self, api, argv):
        out = io.StringIO()
        with unittest.mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t"}), \
                unittest.mock.patch.object(fr, "open_forge", return_value=api), contextlib.redirect_stdout(out):
            os.environ.pop("GITHUB_STEP_SUMMARY", None)
            return fr.main(argv), out.getvalue()

    def test_one_pr_report_reads_only(self):
        api = self.A(self)
        code, out = self.run_main(api, ["--pr", "5"])
        self.assertEqual((code, api.methods), (0, {"GET"}))
        for line in ("| build | 30.0 |", "| review | 30.0 |", "| hand-over | 15.0 |", "| merge | 15.0 |",
                     "QA rounds: 1. Automated checks on the final head: n/a minutes."):
            self.assertIn(line, out)

    def test_one_pr_report_read_error_is_plain(self):
        code, out = self.run_main(self.A(self, urllib.error.URLError("down")), ["--pr", "5"])
        self.assertEqual(code, 1)
        self.assertIn("::error::cannot read PR #5", out)

    def test_section_of_the_full_report_and_its_api_error(self):
        lines = fr.wait_section(self.A(self), [self.PR])
        self.assertIn("| merge | 15.0 | 15.0 | 1 |", lines)
        self.assertIn("| merge | 15.0", fr.render(fr.analyse([], {}, OWNERS), [], datetime.date(2026, 12, 10), waits=lines))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertIsNone(fr.wait_section(self.A(self, urllib.error.URLError("down")), [self.PR]))
        self.assertIn("::warning::change waits left out", out.getvalue())
        for error in (ConnectionResetError("reset"), http.client.RemoteDisconnected("gone")):
            out = io.StringIO()
            with self.subTest(error), contextlib.redirect_stdout(out):
                self.assertIsNone(fr.wait_section(self.A(self, error), [self.PR]))
                self.assertIsNone(fr.merged_prs(unittest.mock.Mock(recent_closed_prs=unittest.mock.Mock(side_effect=error)), NOW))
            self.assertIn("net lines and change waits left out", out.getvalue())

    def test_unknown_argument_exits_2_before_any_call(self):
        for argv in (["--dry-run"], ["--print"], ["--p", "5"], ["--pr", "x"], ["5"]):
            err = io.StringIO()
            with self.subTest(argv), unittest.mock.patch.object(fr, "open_forge") as api, contextlib.redirect_stderr(err):
                with self.assertRaises(SystemExit) as stop:
                    fr.main(argv)
                self.assertEqual(stop.exception.code, 2)
                self.assertIn("error:", err.getvalue())
                api.assert_not_called()


class OwnerWaitNotice(unittest.TestCase):
    class A(Api):
        """Fake GitHub: posted comments are kept and listed back as the bot's."""
        def __init__(self, fail=(), author="github-actions[bot]"):
            super().__init__()
            self.fail, self.author, self.posted, self.comments = fail, author, [], {}

        def paginate(self, path, stop=None):
            return self.comments.get(int(path.split("/")[1]), [])

        def comment(self, n, body):
            if n in self.fail:
                raise fr.ForgeError(403, "Forbidden")
            self.posted.append((n, body))
            self.comments.setdefault(n, []).append({"body": body, "user": {"login": self.author}})

    @staticmethod
    def wait(n, since="2026-12-10T01:00:00Z"):
        return {"number": n, "kind": "pr", "since": since}

    def notify(self, api, waits, owners=("dad",)):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            fr.notify_owner_waits(api, waits, set(owners), 2)
        return out.getvalue()

    def test_once_per_wait_and_again_for_a_new_wait(self):
        api = self.A()
        self.notify(api, [self.wait(7)])
        self.notify(api, [self.wait(7)])
        self.assertEqual(api.posted, [(7, "<!-- botvaerk:owner-wait since=2026-12-10T01:00:00Z -->\n@dad this has waited on you for over 2 hours.")])
        self.notify(api, [self.wait(7, "2026-12-10T09:00:00Z")])
        self.assertEqual(len(api.posted), 2)

    def test_a_marker_from_anyone_else_is_ignored(self):
        api = self.A(author="mallory")
        self.notify(api, [self.wait(7)])
        self.notify(api, [self.wait(7)])
        self.assertEqual(len(api.posted), 2)

    def test_a_failed_post_warns_and_the_others_are_told(self):
        api = self.A(fail=(7,))
        out = self.notify(api, [self.wait(7), self.wait(8)])
        self.assertIn("::warning::owner-wait notice on #7 failed: 403", out)
        self.assertEqual([n for n, _ in api.posted], [8])

    def test_only_checked_logins_are_mentioned(self):
        api = self.A()
        self.notify(api, [self.wait(7)], ("@mom", "dad", "x @mallory", "org/team"))
        self.assertEqual(api.posted[0][1].split("\n")[1], "@dad @mom this has waited on you for over 2 hours.")
        self.assertIn("::warning::", self.notify(self.A(), [self.wait(7)], ("x y",)))

    def test_hourly_run_writes_the_report_even_when_the_post_fails(self):
        m = {**Changes.M, "waiting_over": [self.wait(7)]}
        out = io.StringIO()
        with unittest.mock.patch.object(fr, "flow_data", return_value=(m, [], [])), \
                unittest.mock.patch.dict(os.environ, {"STAGE_BOT_OWNERS": "Dad"}), contextlib.redirect_stdout(out):
            os.environ.pop("GITHUB_STEP_SUMMARY", None)
            self.assertEqual(fr.run_changes(self.A(fail=(7,)), NOW), 0)
            api = self.A()
            self.assertEqual(fr.run_changes(api, NOW), 0)
        self.assertIn("## Flow: clear", out.getvalue())
        self.assertIn("@dad this has waited", api.posted[0][1])

    def test_the_notice_is_never_an_artifact(self):
        from botvaerk_checks.lib import flow
        self.assertEqual(fr.WAIT_MARK, flow.WAIT_MARK)
        notice = c(fr.WAIT_MARK + "since=x -->\nQA by: nobody\n### Gate: Build → Validate\nVerdict: PASS\n")
        i = issue(1, ["stage:validate"])
        self.assertEqual(fr.analyse([i], {1: [notice]}, OWNERS), fr.analyse([i], {}, OWNERS))
        self.assertEqual(fr.gate_events([notice], OWNERS), [])


if __name__ == "__main__":
    unittest.main()
