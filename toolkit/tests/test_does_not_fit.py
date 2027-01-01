"""`does_not_fit` and the param `skip_on_draft` (#519). No network."""
import contextlib
import io
import json
import os
import tempfile
import unittest

from botvaerk_checks import runner
from botvaerk_checks.api import Result, Status
from botvaerk_checks.config import Config, ConfigError
from botvaerk_checks.context.fixture import FixtureContext

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
ID = "build.pr-replaces"


class Probe:
    id = ID
    ran = False

    def run(self, ctx):
        self.ran = True
        return Result(self.id, Status.PASS)


def run(config, pr=None, **data):
    check = Probe()
    ctx = FixtureContext({"pr": {} if pr is None else pr, "config": config, **data})
    return check, runner.run_check(check, ctx)


class DoesNotFitTest(unittest.TestCase):
    def test_a_listed_check_is_skipped_with_the_reason_and_not_run(self):
        check, r = run({"does_not_fit": {ID: "no such thing here"}})
        self.assertEqual((r.status, r.findings), (Status.SKIP, ("does not fit this project: no such thing here",)))
        self.assertFalse(check.ran)

    def test_ids_are_exact(self):
        for key in ("build.*", "build.pr-replace", "BUILD.PR-REPLACES"):
            self.assertEqual(run({"does_not_fit": {key: "why"}})[1].status, Status.PASS, key)

    def test_a_bad_value_or_blank_reason_is_a_config_error(self):
        for bad in (None, [], "x", {ID: ""}, {ID: "  \n"}, {ID: None}, {ID: 1}, {ID: ["why"]}):
            with self.subTest(bad=bad), self.assertRaisesRegex(ConfigError, "does_not_fit"):
                Config({"does_not_fit": bad})
        self.assertNotIn("does_not_fit", Config({"does_not_fit": {}}).unknown_keys)

    def test_a_config_in_the_head_cannot_switch_a_check_off(self):
        off = {"does_not_fit": {ID: "switched off by the PR"}}
        with tempfile.TemporaryDirectory() as d:
            for root, config in (("base", {}), ("head", off)):
                os.makedirs(os.path.join(d, root, ".botvaerk"))
                with open(os.path.join(d, root, ".botvaerk", "config.json"), "w") as f:
                    json.dump(config, f)
            fixture = os.path.join(d, "pr.json")
            with open(fixture, "w") as f:
                json.dump({"pr": {"head_ref": "claude/feat-1-x", "body": ""}, "config": off}, f)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = runner.main(["run", "--event", "pr", "--only", ID, "--context", "fixture", "--fixture", fixture,
                                    "--trusted-root", os.path.join(d, "base"), "--data-root", os.path.join(d, "head"),
                                    "--format", "json"])
        self.assertEqual(code, 1, out.getvalue())
        self.assertNotIn("switched off by the PR", out.getvalue())


class SkipOnDraftTest(unittest.TestCase):
    ON = {"params": {ID: {"skip_on_draft": True}}}

    def test_a_draft_is_skipped_and_a_ready_pr_is_not(self):
        check, r = run(self.ON, {"draft": True})
        self.assertEqual((r.status, r.findings, check.ran), (Status.SKIP, ("PR is a draft",), False))
        for pr in ({"draft": False}, {}):
            self.assertEqual(run(self.ON, pr)[1].status, Status.PASS, pr)

    def test_without_the_param_nothing_changes(self):
        for config in ({}, {"params": {ID: {"skip_on_draft": False}}}):
            self.assertEqual(run(config, {"draft": True})[1].status, Status.PASS)

    def test_a_value_that_is_not_true_or_false_fails(self):
        for value in ("true", 1, 0, None, []):
            for draft in (True, False):
                check, r = run({"params": {ID: {"skip_on_draft": value}}}, {"draft": draft})
                self.assertEqual((r.status, check.ran), (Status.FAIL, False), (value, draft))
                self.assertIn("skip_on_draft", r.findings[0])


class RepoConfigTest(unittest.TestCase):
    def test_botvaerks_own_list_names_real_checks(self):
        with open(os.path.join(ROOT, ".botvaerk", "config.json"), encoding="utf-8") as f:
            data = json.load(f)
        known = {c.id for c in runner.discover(project_dir=None)}
        self.assertEqual(set(data["does_not_fit"]) - known, set())
        self.assertEqual(set(data["params"]) - known, set())
        Config(data)


if __name__ == "__main__":
    unittest.main()
