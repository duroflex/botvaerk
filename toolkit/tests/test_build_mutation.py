import json
import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_mutation import Mutation, ToolMissing, report_runner
from botvaerk_checks.context.fixture import FixtureContext


def ctx(changed, files=None, params=None):
    cfg = {"params": {"build.mutation": params}} if params else {}
    return FixtureContext({"changed_files": changed, "files": files or {}, "config": cfg})


def fake(mutants, killed):
    calls = []

    def runner(c, files, params):
        calls.append(files)
        return mutants, killed
    runner.calls = calls
    return runner


def report(**d):
    return {"mutation-report.json": json.dumps({"scope": "changed-lines", **d})}


class FakeRunnerTest(unittest.TestCase):
    def test_pass_at_threshold(self):
        r = Mutation(fake(10, 8)).run(ctx(["a.py"]))
        self.assertEqual(r.status, Status.PASS)
        self.assertIn("80%", r.evidence)

    def test_fail_below_default_threshold(self):
        r = Mutation(fake(10, 7)).run(ctx(["a.py"]))
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("3 mutants survived", r.findings[0])

    def test_threshold_from_config(self):
        self.assertEqual(Mutation(fake(10, 7)).run(ctx(["a.py"], params={"threshold": 70})).status, Status.PASS)
        self.assertEqual(Mutation(fake(10, 8)).run(ctx(["a.py"], params={"threshold": 90})).status, Status.FAIL)

    def test_no_changed_code_is_explicit_pass_and_tool_not_called(self):
        runner = fake(0, 0)
        r = Mutation(runner).run(ctx(["README.md", "a.js"]))
        self.assertEqual((r.status, r.evidence), (Status.PASS, "n/a: no changed code"))
        self.assertEqual(runner.calls, [])

    def test_test_files_do_not_count_as_code(self):
        r = Mutation(fake(0, 0)).run(ctx(["tests/test_a.py", "x/tests/b.py", "test_c.py", "d_test.py", "conftest.py"]))
        self.assertEqual(r.evidence, "n/a: no changed code")

    def test_exclude_globs_configurable(self):
        r = Mutation(fake(0, 0)).run(ctx(["gen/a.py"], params={"exclude_globs": ["gen/*"]}))
        self.assertEqual(r.evidence, "n/a: no changed code")

    def test_runner_gets_sorted_unique_files(self):
        runner = fake(1, 1)
        Mutation(runner).run(ctx(["b.py", "a.py", "b.py"]))
        self.assertEqual(runner.calls, [["a.py", "b.py"]])

    def test_tool_missing_fails_never_skips(self):
        def boom(c, f, p):
            raise ToolMissing("install mutmut")
        r = Mutation(boom).run(ctx(["a.py"]))
        self.assertEqual((r.status, r.findings), (Status.FAIL, ("install mutmut",)))

    def test_zero_mutants_fails(self):
        self.assertEqual(Mutation(fake(0, 0)).run(ctx(["a.py"])).status, Status.FAIL)


class ReportRunnerTest(unittest.TestCase):
    def run_with(self, files, params=None):
        return Mutation().run(ctx(["a.py"], files, params))

    def test_missing_report_fails(self):
        r = self.run_with({})
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("mutation-report.json is missing", r.findings[0])

    def test_report_pass_and_fail(self):
        self.assertEqual(self.run_with(report(mutants=5, killed=5)).status, Status.PASS)
        self.assertEqual(self.run_with(report(mutants=5, killed=1)).status, Status.FAIL)

    def test_custom_report_path(self):
        files = {"out/m.json": json.dumps({"scope": "changed-lines", "mutants": 2, "killed": 2})}
        self.assertEqual(self.run_with(files, {"report_path": "out/m.json"}).status, Status.PASS)

    def test_whole_repo_scope_rejected(self):
        files = {"mutation-report.json": json.dumps({"scope": "all", "mutants": 5, "killed": 5})}
        r = self.run_with(files)
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("changed-lines", r.findings[0])

    def test_malformed_reports_fail(self):
        for text in ("{nope", "[]", json.dumps({"scope": "changed-lines"}),
                     json.dumps({"scope": "changed-lines", "mutants": 1, "killed": 2}),
                     json.dumps({"scope": "changed-lines", "mutants": "5", "killed": 1}),
                     json.dumps({"scope": "changed-lines", "mutants": True, "killed": True})):
            with self.subTest(text=text):
                self.assertEqual(self.run_with({"mutation-report.json": text}).status, Status.FAIL)

    def test_report_runner_direct(self):
        with self.assertRaises(ToolMissing):
            report_runner(ctx([]), ["a.py"], {})


class EmptyContextTest(unittest.TestCase):
    def test_empty_context_passes_na(self):
        self.assertEqual(Mutation().run(FixtureContext()).evidence, "n/a: no changed code")


if __name__ == "__main__":
    unittest.main()
