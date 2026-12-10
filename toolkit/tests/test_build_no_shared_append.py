import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_no_shared_append import NoSharedAppend
from botvaerk_checks.context.fixture import FixtureContext


def run(changed, labels=(), params=None):
    ev = [{"label": l.get("name") if isinstance(l, dict) else l, "actor": "dad", "action": "labeled"} for l in labels]
    d = {"changed_files": changed, "pr": {"labels": list(labels)}, "label_events": ev, "config": {"owner": "dad"}}
    if params:
        d["config"]["params"] = {"build.no-shared-append": params}
    return NoSharedAppend().run(FixtureContext(d))


class NoSharedAppendTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run(["src/a.py"]).status, Status.PASS)

    def test_pass_with_label(self):
        self.assertEqual(run(["CHANGELOG.md"], ["changelog-edit"]).status, Status.PASS)

    def test_pass_with_dict_label(self):
        self.assertEqual(run(["CHANGELOG.md"], [{"name": "changelog-edit"}]).status, Status.PASS)

    def test_fail(self):
        r = run(["CHANGELOG.md"])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("CHANGELOG.md", r.findings[0])

    def test_fail_custom_param(self):
        self.assertEqual(run(["docs/log.md"], params={"shared_files": ["docs/log.md"]}).status, Status.FAIL)


def run_events(events, labels=("changelog-edit",), owner="dad"):
    d = {"changed_files": ["CHANGELOG.md"], "pr": {"labels": list(labels)}, "label_events": events,
         "config": {"owner": owner}}
    return NoSharedAppend().run(FixtureContext(d))


class OwnerLabelTest(unittest.TestCase):
    def test_owner_label_bypasses(self):
        self.assertEqual(run_events([{"label": "changelog-edit", "actor": "dad", "action": "labeled"}]).status, Status.PASS)

    def test_label_without_event_does_not_bypass(self):
        self.assertEqual(run_events([]).status, Status.FAIL)

    def test_non_owner_label_does_not_bypass(self):
        self.assertEqual(run_events([{"label": "changelog-edit", "actor": "bot", "action": "labeled"}]).status, Status.FAIL)

    def test_unlabeled_by_owner_does_not_bypass(self):
        ev = [{"label": "changelog-edit", "actor": "dad", "action": "labeled"},
              {"label": "changelog-edit", "actor": "dad", "action": "unlabeled"}]
        self.assertEqual(run_events(ev).status, Status.FAIL)
