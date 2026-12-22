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


def run(body="", areas="ai", comments=(), config=None, labels=()):
    if areas:
        body = f"Areas: {areas}\n\n{body}"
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
        r = run(areas="web")
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])

    def test_params_ai_areas(self):
        cfg = {"params": {"ready.guardrails": {"ai_areas": ["area:ml"]}}}
        self.assertEqual(run(areas="ai", config=cfg).status, Status.SKIP)
        self.assertEqual(run(areas="ml", config=cfg).status, Status.FAIL)

    def test_labels_are_not_read(self):
        self.assertEqual(run(areas="", labels=["area:ai"]).status, Status.SKIP)

    def test_areas_line_forms(self):
        for line in ("Areas: web, AI", "- **Areas:** ai", "## Areas: ai", "areas: `ai`."):
            with self.subTest(line=line):
                self.assertEqual(run(line, areas="").status, Status.FAIL)

    def test_hidden_or_prose_areas_do_not_count(self):
        for body in ("<!-- Areas: ai -->", "```\nAreas: ai\n```", "Other Areas: ai", "Areas of concern: ai"):
            with self.subTest(body=body):
                self.assertEqual(run(body, areas="").status, Status.SKIP)

    def test_fail_not_done_alone(self):
        self.assertEqual(run(FULL.replace("considered and not done: no tools yet", "not done")).status, Status.FAIL)

    def test_fail_one_line_names_all_six(self):
        r = run("input guards, tool gate, limits, output guards, human approval, evals: done")
        self.assertEqual(r.status, Status.FAIL)

    def test_fail_to_be_done_later(self):
        self.assertEqual(run(FULL.replace("- limits: done", "- limits: to be done later")).status, Status.FAIL)

    def test_fail_placeholder_reason(self):
        self.assertEqual(run(FULL.replace("no tools yet", "TBD")).status, Status.FAIL)
