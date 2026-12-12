# Unit tests of botvaerk_kanban (metrics, mover, alerts). No network: the GitHub API is faked.
import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone

from botvaerk_kanban import __main__ as cli
from botvaerk_kanban import alerts, metrics, mover

from .fake_gh import FakeApi


def ev(kind, at, label=None):
    return {"event": kind, "at": at, "label": label}


def T(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


H = 3600
FLOW = [
    ev("labeled", "2026-12-01T00:00:00Z", "stage:new"),
    ev("unlabeled", "2026-12-01T02:00:00Z", "stage:new"),
    ev("labeled", "2026-12-01T02:00:00Z", "stage:build"),
    ev("labeled", "2026-12-01T04:00:00Z", "blocked"),
    ev("unlabeled", "2026-12-01T07:00:00Z", "blocked"),
    ev("unlabeled", "2026-12-01T10:00:00Z", "stage:build"),
    ev("labeled", "2026-12-01T10:00:00Z", "stage:validate"),
    ev("closed", "2026-12-01T11:00:00Z"),
]


class MetricsTest(unittest.TestCase):
    def test_stage_lead_and_blocked_time(self):
        r = metrics.compute(FLOW)
        self.assertEqual(r["stage_seconds"], {"new": 2 * H, "ready": 0, "build": 8 * H, "validate": 1 * H,
                                              "deliver": 0, "operate": 0})
        self.assertEqual(r["lead_seconds"], 11 * H)
        self.assertEqual(r["blocked_seconds"], 3 * H)
        self.assertIsNone(r["stage"])

    def test_events_in_any_order(self):
        self.assertEqual(metrics.compute(list(reversed(FLOW))), metrics.compute(FLOW))

    def test_open_issue_has_no_lead_and_counts_to_now(self):
        r = metrics.compute(FLOW[:3], now=T("2026-12-01T05:00:00Z"))
        self.assertIsNone(r["lead_seconds"])
        self.assertEqual(r["stage_seconds"]["build"], 3 * H)
        self.assertEqual((r["stage"], r["stage_since"]), ("build", T("2026-12-01T02:00:00Z")))

    def test_without_now_open_time_stops_at_last_event(self):
        self.assertEqual(metrics.compute(FLOW[:3])["stage_seconds"]["build"], 0)

    def test_blocked_label_still_on_at_close_counts_until_close(self):
        r = metrics.compute([ev("labeled", "2026-12-01T00:00:00Z", "stage:build"),
                             ev("labeled", "2026-12-01T01:00:00Z", "blocked"),
                             ev("closed", "2026-12-01T03:00:00Z")])
        self.assertEqual(r["blocked_seconds"], 2 * H)

    def test_closed_time_does_not_count_and_reopen_resumes(self):
        r = metrics.compute([ev("labeled", "2026-12-01T00:00:00Z", "stage:build"),
                             ev("closed", "2026-12-01T01:00:00Z"),
                             ev("reopened", "2026-12-01T05:00:00Z"),
                             ev("closed", "2026-12-01T06:00:00Z")])
        self.assertEqual(r["stage_seconds"]["build"], 2 * H)
        self.assertEqual(r["lead_seconds"], 2 * H)  # closed gap (1h..5h) is subtracted

    def test_current_stage_is_furthest_and_since_is_last_application(self):
        evs = [ev("labeled", "2026-12-01T00:00:00Z", "stage:build"),
               ev("labeled", "2026-12-01T05:00:00Z", "stage:validate"),
               ev("unlabeled", "2026-12-01T06:00:00Z", "stage:validate"),
               ev("labeled", "2026-12-01T08:00:00Z", "stage:build")]  # back to build, re-applied
        r = metrics.compute(evs, now=T("2026-12-01T09:00:00Z"))
        self.assertEqual((r["stage"], r["stage_since"]), ("build", T("2026-12-01T08:00:00Z")))
        self.assertEqual(r["stage_age"], 1 * H)
        # an earlier stage label added while a later one is on does not change the current stage
        r = metrics.compute([ev("labeled", "2026-12-01T00:00:00Z", "stage:validate"),
                             ev("labeled", "2026-12-01T01:00:00Z", "stage:build")])
        self.assertEqual(r["stage"], "validate")

    def test_ages_count_open_time_only(self):
        evs = [ev("labeled", "2026-12-01T00:00:00Z", "stage:build"),
               ev("labeled", "2026-12-01T00:00:00Z", "blocked"),
               ev("closed", "2026-12-01T01:00:00Z"),
               ev("reopened", "2026-12-11T00:00:00Z")]
        r = metrics.compute(evs, now=T("2026-12-11T02:00:00Z"))
        self.assertEqual(r["stage_age"], 3 * H)
        self.assertEqual(r["blocked_age"], 3 * H)

    def test_label_names_are_case_insensitive(self):
        r = metrics.compute([ev("labeled", "2026-12-01T00:00:00Z", "Stage:Build"),
                             ev("labeled", "2026-12-01T00:00:00Z", "BLOCKED"),
                             ev("closed", "2026-12-01T01:00:00Z")])
        self.assertEqual((r["stage_seconds"]["build"], r["blocked_seconds"]), (1 * H, 1 * H))
        self.assertEqual(metrics.normalize([{"event": "labeled", "created_at": "2026-12-01T00:00:00Z",
                                             "label": {"name": "Stage:Ready"}}])[0]["label"], "stage:ready")

    def test_no_stage_label_means_no_lead_time(self):
        r = metrics.compute([ev("closed", "2026-12-01T01:00:00Z")])
        self.assertIsNone(r["lead_seconds"])

    def test_other_labels_and_unknown_stages_are_ignored(self):
        r = metrics.compute([ev("labeled", "2026-12-01T00:00:00Z", "bug"),
                             ev("labeled", "2026-12-01T00:00:00Z", "stage:weird"),
                             ev("closed", "2026-12-01T01:00:00Z")])
        self.assertEqual(sum(r["stage_seconds"].values()), 0)

    def test_empty(self):
        r = metrics.compute([])
        self.assertEqual((r["lead_seconds"], r["blocked_seconds"], r["stage"]), (None, 0.0, None))

    def test_normalize_github_timeline(self):
        raw = [{"event": "labeled", "created_at": "2026-12-01T00:00:00Z", "label": {"name": "stage:ready"}},
               {"event": "commented", "created_at": "2026-12-01T00:00:00Z"},
               {"event": "closed", "created_at": "2026-12-01T01:00:00Z"}]
        self.assertEqual(metrics.normalize(raw), [ev("labeled", "2026-12-01T00:00:00Z", "stage:ready"),
                                                  ev("closed", "2026-12-01T01:00:00Z")])

    def test_fetch_events_uses_rest_timeline(self):
        api = FakeApi().on("GET", "repos/o/r/issues/7/timeline", [
            {"event": "closed", "created_at": "2026-12-01T01:00:00Z"}])
        self.assertEqual(metrics.fetch_events(api, 7), [ev("closed", "2026-12-01T01:00:00Z")])
        self.assertEqual(api.writes(), [])

    def test_duration_words(self):
        self.assertEqual([metrics.fmt_duration(s) for s in (60 * 12, 5 * H + 600, 51 * H)],
                         ["12m", "5h 10m", "2d 3h"])
        self.assertEqual(metrics.fmt_duration(-500), "0m")


class MoverTest(unittest.TestCase):
    def test_stage_label_to_column(self):
        for stage in metrics.STAGES:
            self.assertEqual(mover.column_for(["bug", "stage:" + stage]), stage.capitalize())

    def test_no_stage_label_is_new(self):
        self.assertEqual(mover.column_for(["bug", "blocked"]), "New")
        self.assertEqual(mover.column_for([]), "New")

    def test_closed_is_done_whatever_the_labels(self):
        self.assertEqual(mover.column_for(["stage:build"], "closed"), "Done")

    def test_furthest_stage_wins(self):
        self.assertEqual(mover.column_for(["stage:build", "stage:validate"]), "Validate")

    def test_api_label_objects_and_unknown_stage(self):
        self.assertEqual(mover.column_for([{"name": "stage:ready"}]), "Ready")
        self.assertEqual(mover.column_for(["stage:weird"]), "New")

    def test_labels_are_case_insensitive_and_share_the_metrics_rule(self):
        self.assertEqual(mover.column_for(["Stage:Build", "STAGE:VALIDATE"]), "Validate")
        self.assertEqual(metrics.current_stage(["build", "validate", "weird"]), "validate")
        self.assertIsNone(metrics.current_stage([]))

    def test_columns(self):
        self.assertEqual(mover.COLUMNS, ("New", "Ready", "Build", "Validate", "Deliver", "Operate", "Done"))


class AlertsTest(unittest.TestCase):
    BUILD = [ev("labeled", "2026-12-01T00:00:00Z", "stage:build")]

    def test_quiet_when_within_limits(self):
        self.assertEqual(alerts.find(self.BUILD, T("2026-12-02T00:00:00Z")), [])
        self.assertEqual(alerts.comment([]), "")

    def test_stage_too_long(self):
        out = alerts.find(self.BUILD, T("2026-12-09T00:00:00Z"))
        self.assertEqual(len(out), 1)
        self.assertIn("In stage build for 8d 0h (limit 168h)", out[0])

    def test_blocked_too_long_counts_current_interval_only(self):
        evs = [ev("labeled", "2026-12-01T00:00:00Z", "blocked"), ev("unlabeled", "2026-12-01T01:00:00Z", "blocked"),
               ev("labeled", "2026-12-05T00:00:00Z", "blocked")]
        self.assertEqual(alerts.find(evs, T("2026-12-06T00:00:00Z"), stage_hours={}), [])
        out = alerts.find(evs, T("2026-12-09T00:00:00Z"), stage_hours={})
        self.assertIn("Blocked for 4d 0h (limit 72h)", out[0])

    def test_thresholds_are_configurable_and_can_be_off(self):
        now = T("2026-12-02T00:00:00Z")
        self.assertEqual(len(alerts.find(self.BUILD, now, stage_hours={"build": 12})), 1)
        self.assertEqual(alerts.find(self.BUILD, T("2027-01-01T00:00:00Z"), stage_hours={}), [])
        b = [ev("labeled", "2026-12-01T00:00:00Z", "blocked")]
        self.assertEqual(alerts.find(b, T("2027-01-01T00:00:00Z"), blocked_hours=None, stage_hours={}), [])

    def test_operate_and_closed_issues_are_not_flagged(self):
        op = [ev("labeled", "2026-12-01T00:00:00Z", "stage:operate")]
        self.assertEqual(alerts.find(op, T("2027-06-01T00:00:00Z")), [])
        self.assertEqual(alerts.find(FLOW, T("2027-06-01T00:00:00Z")), [])

    def test_no_false_alert_right_after_reopen(self):
        evs = [ev("labeled", "2026-12-01T00:00:00Z", "stage:build"),
               ev("labeled", "2026-12-01T00:00:00Z", "blocked"),
               ev("closed", "2026-12-02T00:00:00Z"),
               ev("reopened", "2026-12-20T00:00:00Z")]
        self.assertEqual(alerts.find(evs, T("2026-12-20T01:00:00Z")), [])
        out = alerts.find(evs, T("2026-12-23T00:00:00Z"))  # 1d + 3d open: blocked over 72h
        self.assertEqual(len(out), 1)
        self.assertIn("Blocked for 4d 0h", out[0])

    def test_threshold_is_strictly_greater_than(self):
        self.assertEqual(alerts.find(self.BUILD, T("2026-12-08T00:00:00Z")), [])
        self.assertEqual(len(alerts.find(self.BUILD, T("2026-12-08T00:00:01Z"))), 1)

    def test_back_to_earlier_stage_restarts_age(self):
        evs = self.BUILD + [ev("labeled", "2026-12-05T00:00:00Z", "stage:validate"),
                            ev("unlabeled", "2026-12-08T00:00:00Z", "stage:validate"),
                            ev("labeled", "2026-12-08T00:00:00Z", "stage:build")]
        self.assertEqual(alerts.find(evs, T("2026-12-09T00:00:00Z")), [])

    def test_comment_text_has_marker(self):
        text = alerts.comment(["Blocked for 4d 0h."])
        self.assertTrue(text.startswith(alerts.MARKER))
        self.assertIn("- Blocked for 4d 0h.", text)


class CliTest(unittest.TestCase):
    def run_cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(list(argv))
        return code, out.getvalue()

    def test_column(self):
        self.assertEqual(self.run_cli("column", "--labels", "bug, stage:deliver"), (0, "Deliver\n"))
        self.assertEqual(self.run_cli("column", "--labels", "stage:build", "--state", "closed"), (0, "Done\n"))

    def test_metrics_and_alerts_from_file(self):
        raw = [{"event": "labeled", "created_at": "2020-01-01T00:00:00Z", "label": {"name": "stage:build"}}]
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "t.json")
            with open(path, "w") as f:
                json.dump(raw, f)
            code, text = self.run_cli("alerts", "--events", path, "--stage-hours", "build=1")
            self.assertEqual(code, 0)
            self.assertIn("In stage build", text)
            self.assertIn("Lead time: not closed yet", self.run_cli("metrics", "--events", path)[1])
            self.assertEqual(self.run_cli("alerts", "--events", path, "--stage-hours", "build=99999999")[1], "")
            with self.assertRaises(SystemExit):
                self.run_cli("alerts", "--events", path, "--stage-hours", "nope=1")


if __name__ == "__main__":
    unittest.main()
