import unittest

from botvaerk_checks import runner
from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_pr_closes import PrCloses
from botvaerk_checks.context.fixture import FixtureContext

from .helpers import pr

BAD = pr("claude/feat-1-x", "")


def run(**extra):
    return runner.run_check(PrCloses(), FixtureContext({**BAD, **extra}))


class WaiverTest(unittest.TestCase):
    def test_unwaived_fails(self):
        self.assertEqual(run().status, Status.FAIL)

    def test_owner_label_waives(self):
        for label in ("gate:waived", "gate:waived:build.pr-closes"):
            r = run(config={"owner": "dad"}, labels=[label], label_events=[{"label": label, "actor": "dad"}])
            self.assertEqual(r.status, Status.WAIVED)
            self.assertIn("dad", r.evidence)

    def test_other_check_label_does_not_waive(self):
        r = run(config={"owner": "dad"}, labels=["gate:waived:other.id"],
                label_events=[{"label": "gate:waived:other.id", "actor": "dad"}])
        self.assertEqual(r.status, Status.FAIL)

    def test_non_owner_label_ignored_and_noted(self):
        r = run(config={"owner": "dad"}, labels=["gate:waived"],
                label_events=[{"label": "gate:waived", "actor": "bot"}])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("non-owner", r.evidence)

    def test_no_owner_configured_ignores_labels(self):
        r = run(labels=["gate:waived"],
                label_events=[{"label": "gate:waived", "actor": ""}])
        self.assertEqual(r.status, Status.FAIL)

    def test_config_waiver_glob_reports_reason(self):
        r = run(config={"waivers": {"build.*": "legacy repo, #12"}})
        self.assertEqual(r.status, Status.WAIVED)
        self.assertIn("legacy repo, #12", r.evidence)

    def test_last_event_unlabeled_does_not_waive(self):
        ev = [{"label": "gate:waived", "actor": "dad", "action": "labeled"},
              {"label": "gate:waived", "actor": "dad", "action": "unlabeled"}]
        r = run(config={"owner": "dad"}, labels=["gate:waived"], label_events=ev)
        self.assertEqual(r.status, Status.FAIL)

    def test_last_event_labeled_after_unlabeled_waives(self):
        ev = [{"label": "gate:waived", "actor": "dad", "action": "unlabeled"},
              {"label": "gate:waived", "actor": "dad"}]
        r = run(config={"owner": "dad"}, labels=["gate:waived"], label_events=ev)
        self.assertEqual(r.status, Status.WAIVED)

    def test_label_not_currently_present_does_not_waive(self):
        r = run(config={"owner": "dad"}, labels=[], label_events=[{"label": "gate:waived", "actor": "dad"}])
        self.assertEqual(r.status, Status.FAIL)

    def test_owner_compare_case_insensitive(self):
        r = run(config={"owner": "Dad"}, labels=["gate:waived"],
                label_events=[{"label": "gate:waived", "actor": "dAD", "action": "labeled"}])
        self.assertEqual(r.status, Status.WAIVED)

    def test_empty_config_reason_ignored_and_noted(self):
        for reason in ("", "   "):
            r = run(config={"waivers": {"build.*": reason}})
            self.assertEqual(r.status, Status.FAIL)
            self.assertIn("waiver ignored: empty reason", r.evidence)
