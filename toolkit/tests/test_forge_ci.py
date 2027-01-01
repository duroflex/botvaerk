import contextlib
import inspect
import io
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from botvaerk_checks import runner
from botvaerk_checks.api import Result, Status
from botvaerk_checks.config import Config, ConfigError
from botvaerk_checks.context.fixture import FixtureContext
from botvaerk_forge import FORGES, UnknownForge, ci, forge_name

def printed(fn, *args, **kw):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        fn(*args, **kw)
    return out.getvalue()


class CiTest(unittest.TestCase):
    def test_what_the_job_says(self):
        env = {"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t", "GITHUB_EVENT_NAME": "push", "GITHUB_RUN_ID": "5",
               "GITHUB_REF_NAME": "main", "GITHUB_WORKFLOW_REF": "o/r/w.yml@x", "GITHUB_EVENT_PATH": "/e"}
        self.assertEqual([f(env) for f in (ci.repo, ci.token, ci.event_name, ci.run_id, ci.ref_name, ci.workflow_ref, ci.event_path)],
                         ["o/r", "t", "push", "5", "main", "o/r/w.yml@x", "/e"])
        self.assertEqual((ci.repo({}), ci.var("repo", {})), ("", "GITHUB_REPOSITORY"))
        with self.assertRaises(UnknownForge):
            ci.repo({"BOTVAERK_FORGE": "other"})

    def test_event_summary_and_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            event, summary, output = (os.path.join(tmp, n) for n in ("e.json", "s.md", "o"))
            with open(event, "w", encoding="utf-8") as f:
                json.dump({"a": 1}, f)
            env = {"GITHUB_EVENT_PATH": event, "GITHUB_STEP_SUMMARY": summary, "GITHUB_OUTPUT": output}
            self.assertEqual(ci.event(env=env), {"a": 1})
            self.assertTrue(ci.write_summary("x", env))
            ci.write_summary("y\n", env)
            ci.set_output("one", "v", env)
            ci.set_output("two", "a\nevil=1", env)
            with open(summary, encoding="utf-8") as f:
                self.assertEqual(f.read(), "xy\n")
            with open(output, encoding="utf-8") as f:
                lines = f.read().split("\n")
        mark = lines[1].removeprefix("two<<")
        self.assertEqual(lines, ["one=v", f"two<<{mark}", "a", "evil=1", mark, ""])
        self.assertTrue(mark.startswith("EOF_"))
        self.assertFalse(ci.write_summary("x", {}))
        with self.assertRaises(ValueError):
            ci.set_output("a=b", "v", {})

    def test_log_commands_stay_on_one_line(self):
        self.assertEqual(printed(ci.error, "no\n::add-mask::x 5%\r"), "::error::no%0A::add-mask::x 5%25%0D\n")
        self.assertEqual(printed(ci.warning, "w", title="a: b, c"), "::warning title=a%3A b%2C c::w\n")


class OnlyOneHost:
    id, stage, owner, events, requires = "build.x", "build", "developer", frozenset({"pr"}), frozenset()
    forge = "github"

    def run(self, ctx):
        return Result(self.id, Status.PASS)


class ProjectForgeTest(unittest.TestCase):
    def run_on(self, data, env=None):
        ctx = FixtureContext()
        ctx.config = Config(data)
        with mock.patch.dict(os.environ, env or {}), mock.patch.dict(FORGES, {"other": None}):
            return runner.run_check(OnlyOneHost(), ctx)

    def test_name_order(self):
        with mock.patch.dict(FORGES, {"a": None, "b": None, "c": None}):
            self.assertEqual(forge_name("a", "b", {"BOTVAERK_FORGE": "c"}), "a")
            self.assertEqual(forge_name(None, "b", {"BOTVAERK_FORGE": "c"}), "c")
            self.assertEqual(forge_name(None, "b", {}), "b")
            self.assertEqual(forge_name(env={}), "github")

    def test_a_github_check_is_skipped_on_another_host(self):
        self.assertEqual(self.run_on({}).status, Status.PASS)
        with mock.patch.dict(FORGES, {"other": None}):
            r = self.run_on({"forge": "other"})
        self.assertEqual((r.status, r.findings), (Status.SKIP, ("only for projects on github",)))
        self.assertEqual(self.run_on({}, {"BOTVAERK_FORGE": "other"}).status, Status.SKIP)

    def test_a_wrong_name_is_an_error_never_a_skip(self):
        for bad in ("gitlab", "", None, 1, ["github"]):
            with self.assertRaises(ConfigError, msg=bad):
                Config({"forge": bad})
        with self.assertRaises(UnknownForge):
            self.run_on({}, {"BOTVAERK_FORGE": "nope"})

    def test_a_check_for_an_unknown_host_is_refused(self):
        for bad in ("githbu", "GitHub", "", ["github"]):
            check = type("Typo", (OnlyOneHost,), {"forge": bad})()
            with mock.patch.object(runner, "_modules", return_value=[(SimpleNamespace(CHECKS=[check]), False)]):
                with self.assertRaisesRegex(runner.RunnerError, "forge must be one of: github", msg=bad):
                    runner.discover(None)

    def test_every_check_on_workflow_files_says_it_is_for_github(self):
        marked = 0
        for check in runner.discover(None):
            source = inspect.getsource(sys.modules[type(check).__module__]).replace("\\", "")
            if "is_workflow" in source or ".github/workflows" in source:
                self.assertEqual(getattr(check, "forge", None), "github", check.id)
                marked += 1
        self.assertGreaterEqual(marked, 8)


if __name__ == "__main__":
    unittest.main()
