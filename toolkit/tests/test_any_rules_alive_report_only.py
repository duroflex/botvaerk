"""params report_only of any.rules-alive: flags that would FAIL come back as WARN; nothing else is downgraded."""
import json
import os
import tempfile
import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.lib import rules as rl

from .helpers import cli3, fixture_file, pr
from .test_any_rules_alive import WF, WF_TEXT, rule, run


def cfg(value):
    return {"params": {"any.rules-alive": {"report_only": value}}}


TWO_BLOCKING = [rule(id="a", enforced_by=None), rule(id="b", enforced_by=None)]


class ReportOnlyTest(unittest.TestCase):
    def test_default_and_false_still_fail(self):
        for config in (None, cfg(False), {"params": {"any.rules-alive": {}}}):
            with self.subTest(config=config):
                r = run(TWO_BLOCKING, config=config)
                self.assertEqual(r.status, Status.FAIL)
                self.assertFalse(any("REPORT ONLY" in f for f in r.findings))

    def test_true_downgrades_to_warn_with_leading_count(self):
        plain = run(TWO_BLOCKING)
        r = run(TWO_BLOCKING, config=cfg(True))
        self.assertEqual(r.status, Status.WARN)
        self.assertEqual(r.findings[0], "REPORT ONLY: 2 flag(s) would FAIL")
        self.assertEqual(r.findings[1:], plain.findings)  # findings unchanged, only prefixed
        self.assertEqual(r.evidence, plain.evidence)  # evidence and the per-role liveness line unchanged
        self.assertIn("[qa]", r.findings[1])
        self.assertIn("qa: 2 flagged", r.evidence)

    def test_count_is_blocking_flags_only(self):
        warn_only = rule(id="w", decision="none-recorded")
        r = run([rule(id="a", enforced_by=None), warn_only], config=cfg(True))
        self.assertEqual(r.status, Status.WARN)
        self.assertEqual(r.findings[0], "REPORT ONLY: 1 flag(s) would FAIL")
        self.assertEqual(len(r.findings), 3)  # the lead, the blocking flag, the warning flag

    def test_true_without_blocking_flags_is_not_labelled(self):
        ok = run([rule()], config=cfg(True))
        self.assertEqual(ok.status, Status.PASS)
        w = run([rule(decision="none-recorded")], config=cfg(True))
        self.assertEqual(w.status, Status.WARN)
        self.assertFalse(any("REPORT ONLY" in f for f in w.findings))

    def test_non_bool_is_a_config_error_and_fails(self):
        for v in ("true", "false", 1, 0, "yes", [], {}, [True]):
            with self.subTest(v=v):
                r = run([rule()], config=cfg(v))
                self.assertEqual(r.status, Status.FAIL)
                self.assertIn("report_only must be true or false", r.findings[0])
        self.assertEqual(run([rule()], config=cfg(None)).status, Status.PASS)  # null is unset
        self.assertEqual(run([rule()], config=cfg(False)).status, Status.PASS)

    def test_non_bool_fails_even_without_a_rules_file(self):
        r = run("[]", config=cfg("true"))
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("report_only", r.findings[0])

    def test_errors_are_not_downgraded(self):
        cases = {
            "parse error": run("{not json", config=cfg(True)),
            "empty rules": run([], config=cfg(True)),
            "bad default_max_age": run([rule()], config={"params": {"any.rules-alive": {"report_only": True, "default_max_age_days": 0}}}),
            "bad rule field": run([rule(max_age_days=0)], config=cfg(True)),
        }
        for name, r in cases.items():
            with self.subTest(name):
                self.assertEqual(r.status, Status.FAIL, r)
                self.assertFalse(any("REPORT ONLY" in f for f in r.findings))

    def test_missing_file_in_use_and_no_trusted_root_still_fail(self):
        from botvaerk_checks.checks.any_rules_alive import RulesAlive
        from botvaerk_checks.context.fixture import FixtureContext
        from .test_any_rules_alive import TODAY
        gone = FixtureContext({"files": {}, "trusted_files": {WF: WF_TEXT}, "config": {"params": {"any.rules-alive": {"report_only": True, "required": True}}}})
        self.assertEqual(RulesAlive(today=TODAY, known_checks=lambda: ["build.pr-size"]).run(gone).status, Status.FAIL)
        from botvaerk_checks.config import Config
        from botvaerk_checks.context.trust import TrustDefaults

        class Raw(TrustDefaults):
            config = Config(cfg(True))
            read = staticmethod(lambda p: json.dumps({"rules": [rule()]}) if p == rl.PATH else None)
        r = RulesAlive(today=TODAY).run(Raw())
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("no trusted root", r.findings[0])

    def test_wiring_flags_are_downgraded_too(self):
        r = run([rule()], files={WF: "run: echo none"}, trusted={rl.PATH: json.dumps({"rules": [rule()]}), WF: "run: echo none"}, config=cfg(True))
        self.assertEqual(r.status, Status.WARN)
        self.assertTrue(r.findings[0].startswith("REPORT ONLY: 1 flag(s)"))

    def test_unverified_warn_is_unchanged_by_report_only(self):
        r = run([rule()], config=cfg(True), strict=True)
        self.assertEqual(r.status, Status.WARN)
        self.assertIn("UNVERIFIED", r.findings[0])

    def test_check_report_only_unit(self):
        self.assertIs(rl.check_report_only(None), False)
        self.assertIs(rl.check_report_only(True), True)
        self.assertIs(rl.check_report_only(False), False)
        for v in (1, 0, "true", [], {}):
            with self.assertRaises(rl.RulesError):
                rl.check_report_only(v)

    def test_blocking_count_unit(self):
        warn = sorted(rl.WARN_FLAGS)[0]
        self.assertEqual(rl.blocking_count({}), 0)
        self.assertEqual(rl.blocking_count({"qa": [("a", warn, "s"), ("b", "no-enforcement", "s")], "ux": [("c", "no-enforcement", "s")]}), 2)


def unwired_rules():
    # the CLI uses the real clock, so the rule must have run today
    return json.dumps({"rules": [rule(enforced_by=None, last_run=rl.utc_today().isoformat())]})


class CliTest(unittest.TestCase):
    """End to end through the CLI: the trusted config decides, the PR head cannot, and WARN exits 0."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.trusted, self.head = os.path.join(self.d, "trusted"), os.path.join(self.d, "head")
        self.fx = fixture_file(self.d, pr("claude/feat-1-x", "Closes #1"))

    def write(self, root, rel, text):
        p = os.path.join(root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)

    def go(self, trusted_cfg, head_cfg=None):
        self.write(self.trusted, rl.PATH, unwired_rules())
        if trusted_cfg is not None:
            self.write(self.trusted, ".botvaerk/config.json", json.dumps(trusted_cfg))
        self.write(self.head, ".botvaerk/config.json", json.dumps(head_cfg or {}))
        rc, out, err = cli3("run", "--event", "pr", "--fixture", self.fx, "--format", "json", "--only", "any.rules-alive",
                            "--trusted-root", self.trusted, "--data-root", self.head)
        return rc, {r["check_id"]: r for r in json.loads(out)}["any.rules-alive"], err

    def test_trusted_true_exits_zero_on_warn(self):
        rc, res, err = self.go(cfg(True))
        self.assertEqual(res["status"], "WARN", res)
        self.assertEqual(rc, 0, err)
        self.assertEqual(res["findings"][0], "REPORT ONLY: 1 flag(s) would FAIL")

    def test_default_exits_one_on_fail(self):
        rc, res, _ = self.go(None)
        self.assertEqual((rc, res["status"]), (1, "FAIL"))
        rc, res, _ = self.go(cfg(False))
        self.assertEqual((rc, res["status"]), (1, "FAIL"))

    def test_head_cannot_set_report_only(self):
        rc, res, _ = self.go(None, head_cfg=cfg(True))
        self.assertEqual((rc, res["status"]), (1, "FAIL"))
        rc, res, _ = self.go(cfg(False), head_cfg=cfg(True))
        self.assertEqual((rc, res["status"]), (1, "FAIL"))

    def test_head_cannot_unset_report_only(self):
        rc, res, _ = self.go(cfg(True), head_cfg=cfg(False))
        self.assertEqual((rc, res["status"]), (0, "WARN"))

    def test_non_bool_in_trusted_config_exits_one(self):
        rc, res, _ = self.go(cfg("true"))
        self.assertEqual((rc, res["status"]), (1, "FAIL"))

    def test_summary_shows_flag_count_and_markdown_exits_zero(self):
        self.write(self.trusted, rl.PATH, unwired_rules())
        self.write(self.trusted, ".botvaerk/config.json", json.dumps(cfg(True)))
        s = os.path.join(self.d, "summary.md")
        os.environ["GITHUB_STEP_SUMMARY"] = s
        try:
            rc, out, _ = cli3("run", "--event", "pr", "--fixture", self.fx, "--only", "any.rules-alive",
                              "--trusted-root", self.trusted, "--data-root", self.head)
        finally:
            del os.environ["GITHUB_STEP_SUMMARY"]
        self.assertEqual(rc, 0)
        self.assertIn("1 warnings", out)
        with open(s) as f:
            self.assertIn("REPORT ONLY: 1 flag(s) would FAIL", f.read())


if __name__ == "__main__":
    unittest.main()
