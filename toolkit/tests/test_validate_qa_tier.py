import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.validate_qa_tier import ValidateQaTier
from botvaerk_checks.context.fixture import FixtureContext
from botvaerk_checks.lib.qa_tier import tier


def report(model):
    return [{"body": f"### QA report\nQA by: qa-thread | {model}\nOverall: PASS"}]


def run(files, lines, comments=(), config=None, issue=None):
    return ValidateQaTier().run(FixtureContext({"pr": {"additions": lines, "deletions": 0}, "changed_files": files,
                                                "comments": list(comments), "config": config, "issue": issue}))


DEEP = ["docs/adr/0001-x.md"]
OPUS_ISSUE = {"number": 1, "body": "Built by: build-thread | Claude Opus 4"}


class TierTest(unittest.TestCase):
    def test_tiers(self):
        self.assertEqual(tier(["docs/a.md"], 3), "trivial")
        self.assertEqual(tier(["docs/a.md"], 50), "light")
        self.assertEqual(tier(["docs/a.md"], 401), "deep")
        self.assertEqual(tier(["docs/a.md", "b.md"], 3), "light")
        for f in (".github/workflows/ci.yml", "src/token_store.py", "docs/adr/0001-x.md", "app/security/a.py", "toolkit/x.py"):
            self.assertEqual(tier([f], 1), "deep", f)

    def test_unmeasured_lines_is_light(self):
        self.assertEqual(tier(["a.md"], None), "light")

    def test_params_override(self):
        self.assertEqual(tier(["x/y.md"], 1, {"risky_globs": ["x/*"]}), "deep")
        self.assertEqual(tier(["docs/adr/a.md"], 1, {"risky_globs": ["x/*"]}), "trivial")


class QaTierCheckTest(unittest.TestCase):
    def test_pass_evidence(self):
        r = run(["a.md"], 50)
        self.assertEqual(r.status, Status.PASS)
        self.assertIn("tier=light; QA model should be:", r.evidence)

    def test_pass_deep_with_opus(self):
        self.assertEqual(run([".github/workflows/a.yml"], 5, report("Claude Opus 4")).status, Status.PASS)

    def test_fail_deep_without_opus(self):
        r = run([".github/workflows/a.yml"], 5, report("Sonnet"))
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("tier=deep", r.evidence)

    def test_warn_light_with_opus(self):
        self.assertEqual(run(["a.md"], 50, report("Opus")).status, Status.WARN)

    def test_skip_no_pr(self):
        r = ValidateQaTier().run(FixtureContext())
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])

    def test_deep_for_plugin_hooks(self):
        r = run(["plugins/botvaerk/hooks/guard.py"], 5)
        self.assertIn("tier=deep", r.evidence)


class OpusBuilderTest(unittest.TestCase):
    def test_ac1_sonnet_qa_passes_on_opus_built_deep(self):
        r = run(DEEP, 5, report("Claude Sonnet 4"), issue=OPUS_ISSUE)
        self.assertEqual(r.status, Status.PASS)
        self.assertIn("builder was Opus", r.evidence)

    def test_ac2_haiku_and_opus_qa_fail_on_opus_built_deep(self):
        for model in ("Claude Haiku 4", "Claude Opus 4"):
            r = run(DEEP, 5, report(model), issue=OPUS_ISSUE)
            self.assertEqual(r.status, Status.FAIL, model)
        self.assertIn("Sonnet", run(DEEP, 5, report("Opus"), issue=OPUS_ISSUE).findings[0])

    def test_ac3_unchanged_when_builder_not_opus_or_unknown(self):
        sonnet_issue = {"number": 1, "body": "Built by: build-thread | Claude Sonnet 4"}
        for issue in (sonnet_issue, None, {"number": 1, "body": "no builder"}):
            self.assertEqual(run(DEEP, 5, report("Sonnet"), issue=issue).status, Status.FAIL)
            self.assertEqual(run(DEEP, 5, report("Opus"), issue=issue).status, Status.PASS)
        self.assertEqual(run(["a.md"], 50, report("Opus"), issue=sonnet_issue).status, Status.WARN)

    def test_builder_from_pr_body(self):
        ctx = FixtureContext({"pr": {"additions": 5, "deletions": 0, "body": "Built by: b | Opus"}, "changed_files": DEEP,
                              "comments": report("Sonnet")})
        self.assertEqual(ValidateQaTier().run(ctx).status, Status.PASS)


class MultiBuilderTierTest(unittest.TestCase):
    ISSUE = {"number": 1, "body": "Built by: t1 | Opus 5.5\nBuilt by: t2 | Sonnet 5.5"}
    WF = [".github/workflows/a.yml"]

    def test_haiku_qa_passes_with_a_trade_off_note(self):
        r = run(self.WF, 5, report("Haiku 4.5"), issue=self.ISSUE)
        self.assertEqual(r.status, Status.PASS)
        self.assertIn("weaker-than-ideal", r.evidence)

    def test_opus_or_sonnet_qa_fails(self):
        for m in ("Opus 5.5", "Sonnet 5.5"):
            self.assertEqual(run(self.WF, 5, report(m), issue=self.ISSUE).status, Status.FAIL, m)

    def test_single_opus_builder_with_opus_qa_fails(self):
        self.assertEqual(run(self.WF, 5, report("Opus 5.5"), issue=OPUS_ISSUE).status, Status.FAIL)
