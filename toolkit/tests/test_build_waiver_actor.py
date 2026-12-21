import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_waiver_actor import WaiverActor
from botvaerk_checks.context.fixture import FixtureContext


def ev(label, actor, action="labeled", number=5):
    return {"label": label, "actor": actor, "action": action, "number": number}


def run(labels, events, config=None, repo="own/r", pr_labels=None):
    return WaiverActor().run(FixtureContext({"labels": labels, "label_events": events, "config": config, "repo": repo,
                                             "pr": {"labels": pr_labels or []}}))


class WaiverActorTest(unittest.TestCase):
    def test_no_waiver_label_passes(self):
        self.assertEqual(run(["bug"], []).status, Status.PASS)

    def test_owner_passes_case_insensitive(self):
        self.assertEqual(run(["gate:waived"], [ev("gate:waived", "OWN")]).status, Status.PASS)

    def test_other_actor_fails_and_is_named(self):
        r = run(["gate:waived"], [ev("gate:waived", "eve")])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("eve", r.findings[0])

    def test_prefix_label(self):
        self.assertEqual(run(["gate:waived:build.pr-size"], [ev("gate:waived:build.pr-size", "eve")]).status, Status.FAIL)
        self.assertEqual(run(["gate:waived:build.pr-size"], [ev("gate:waived:build.pr-size", "own")]).status, Status.PASS)
        self.assertEqual(run(["gate:waivedx-not"], [], ).status, Status.FAIL)  # prefix match is plain startswith
        self.assertEqual(run(["gate:other"], [ev("gate:other", "eve")]).status, Status.PASS)

    def test_removed_and_readded_by_someone_else_fails(self):
        e = [ev("gate:waived", "own"), ev("gate:waived", "own", "unlabeled"), ev("gate:waived", "eve")]
        self.assertEqual(run(["gate:waived"], e).status, Status.FAIL)

    def test_readded_by_owner_after_other_passes(self):
        e = [ev("gate:waived", "eve"), ev("gate:waived", "eve", "unlabeled"), ev("gate:waived", "own")]
        self.assertEqual(run(["gate:waived"], e).status, Status.PASS)

    def test_label_without_event_fails(self):
        r = run(["gate:waived"], [])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("unknown", r.findings[0])

    def test_pr_and_issue_judged_separately(self):
        e = [ev("gate:waived", "own", number=5), ev("gate:waived", "eve", number=7)]
        self.assertEqual(run(["gate:waived"], e).status, Status.FAIL)
        e = [ev("gate:waived", "own", number=5), ev("gate:waived", "own", number=7)]
        self.assertEqual(run(["gate:waived"], e).status, Status.PASS)

    def test_label_on_pr_only_in_pr_dict(self):
        self.assertEqual(run([], [ev("gate:waived", "eve")], pr_labels=["gate:waived"]).status, Status.FAIL)

    def test_params(self):
        cfg = {"params": {"build.waiver-actor": {"labels": ["ok:"], "owners": ["boss", "deputy"]}}}
        self.assertEqual(run(["ok:x"], [ev("ok:x", "Deputy")], cfg).status, Status.PASS)
        self.assertEqual(run(["ok:x"], [ev("ok:x", "own")], cfg).status, Status.FAIL)
        self.assertEqual(run(["gate:waived"], [ev("gate:waived", "eve")], cfg).status, Status.PASS)  # label not configured

    def test_no_owner_known_fails(self):
        self.assertEqual(run(["gate:waived"], [ev("gate:waived", "own")], repo=None).status, Status.FAIL)
