import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.ready_guardrails import Guardrails
from botvaerk_checks.context.fixture import FixtureContext

FULL = "\n".join([
    "- input guards: done",
    "- tool gate: considered and not done: no tools yet",
    "- limits: done",
    "- output guards: done",
    "- human approval: considered and not done: read-only",
    "- evals: done",
])


def run(body="", labels=("area:ai",), comments=(), config=None):
    d = {"issue": {"number": 7, "body": body, "labels": list(labels)}, "comments": list(comments)}
    if config:
        d["config"] = config
    return Guardrails().run(FixtureContext(d))


class GuardrailsTest(unittest.TestCase):
    def test_pass_body(self):
        self.assertEqual(run(FULL).status, Status.PASS)

    def test_pass_comment(self):
        self.assertEqual(run("", comments=[{"body": FULL}]).status, Status.PASS)

    def test_fail_missing_layer(self):
        r = run(FULL.replace("- evals: done", ""))
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("evals", r.findings[0])

    def test_fail_not_done_without_reason(self):
        r = run(FULL.replace(": no tools yet", ""))
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("tool gate", r.findings[0])

    def test_skip_not_ai(self):
        r = run(labels=["area:web"])
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])

    def test_params_ai_areas(self):
        cfg = {"params": {"ready.guardrails": {"ai_areas": ["area:ml"]}}}
        self.assertEqual(run(labels=["area:ai"], config=cfg).status, Status.SKIP)
        self.assertEqual(run(labels=["area:ml"], config=cfg).status, Status.FAIL)
