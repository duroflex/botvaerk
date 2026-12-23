import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_mutation import Mutation, ParamError, ToolMissing, is_test_path, read_params, report_runner
from botvaerk_checks.context.fixture import FixtureContext

SHA = "a" * 40


def ctx(changed, files=None, params=None, tree=None, **extra):
    cfg = {"params": {"build.mutation": {"enabled": True, **(params or {})}}}
    data = {"changed_files": changed, "files": files or {}, "config": cfg, "head_sha": SHA, **extra}
    if tree is not None:
        data["tree"] = tree
    return FixtureContext(data)


def fake(mutants, killed):
    calls = []

    def runner(c, files, params):
        calls.append(files)
        return mutants, killed
    runner.calls = calls
    return runner


class FakeRunnerTest(unittest.TestCase):
    def test_pass_at_threshold(self):
        r = Mutation(fake(10, 8)).run(ctx(["a.py"]))
        self.assertEqual(r.status, Status.PASS)
        self.assertEqual(r.evidence, "8/10 mutants killed = 80.0%, threshold 80%, 1 files")

    def test_fractional_boundary(self):
        self.assertEqual(Mutation(fake(1000, 799)).run(ctx(["a.py"])).status, Status.FAIL)  # 79.9%
        self.assertEqual(Mutation(fake(1000, 800)).run(ctx(["a.py"])).status, Status.PASS)
        self.assertEqual(Mutation(fake(1000, 799)).run(ctx(["a.py"], params={"threshold": 79})).status, Status.PASS)

    def test_fail_below_default_threshold(self):
        r = Mutation(fake(10, 7)).run(ctx(["a.py"]))
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("mutation score 70.0% on changed lines is below 80%; 3 mutants survived", r.findings[0])

    def test_threshold_from_config(self):
        self.assertEqual(Mutation(fake(10, 7)).run(ctx(["a.py"], params={"threshold": 70})).status, Status.PASS)
        self.assertEqual(Mutation(fake(10, 8)).run(ctx(["a.py"], params={"threshold": 90})).status, Status.FAIL)

    def test_threshold_validated(self):
        for v in ("80", 0, -5, 101, 79.5, True, None, [80]):
            with self.subTest(v=v):
                r = Mutation(fake(10, 10)).run(ctx(["a.py"], params={"threshold": v}))
                self.assertEqual(r.status, Status.FAIL)
                self.assertIn("params threshold must be a whole number from 1 to 100", r.findings[0])
                self.assertNotIn("crashed", r.findings[0])
        for v in (1, 100):
            self.assertEqual(Mutation(fake(10, 10)).run(ctx(["a.py"], params={"threshold": v})).status, Status.PASS)

    def test_exclude_globs_validated(self):
        for g in ("*", ["*"], ["**/*.py"], ["*.py"], [""], [5], ["./"], ["  "], ["**.py"], ["*py"], ["*.py*"], ["?*.py"], ["[a-z]*.py"],
                  ["gen/*"], ["*test*"], ["a*tests"], ["tests*/x"], ["*.py", "tests/*"]):
            with self.subTest(g=g):
                r = Mutation(fake(10, 10)).run(ctx(["a.py"], params={"exclude_globs": g}))
                self.assertEqual(r.status, Status.FAIL)
                self.assertIn("exclude_globs", r.findings[0])
        with self.assertRaises(ParamError):
            read_params({"exclude_globs": ["*"]})
        self.assertEqual(read_params({}), (80, None))
        self.assertEqual(read_params({"exclude_globs": ["gen/tests/*"]}), (80, ["gen/tests/*"]))
        for ok in (["tests/*"], ["**/test/**"], ["test_*.py"], ["**/*_test.py"], ["a/tests/gen_*.py"], ["pkg/test_*"]):
            self.assertEqual(read_params({"exclude_globs": ok}), (80, ok))

    def test_no_changed_code_is_explicit_pass_and_tool_not_called(self):
        runner = fake(0, 0)
        r = Mutation(runner).run(ctx(["README.md", "a.js", "types.pyi"]))
        self.assertEqual((r.status, r.evidence), (Status.PASS, "n/a: no changed code"))
        self.assertEqual(runner.calls, [])

    def test_test_files_do_not_count_as_code(self):
        r = Mutation(fake(0, 0)).run(ctx(["tests/test_a.py", "x/tests/b.py", "test_c.py", "d_test.py", "conftest.py", "src/test_x.py", "a/test/b.py"]))
        self.assertEqual(r.evidence, "n/a: no changed code")

    def test_test_matching_is_by_path_component(self):
        self.assertTrue(is_test_path("tests/a.py"))
        self.assertTrue(is_test_path("pkg/tests/a.py"))
        self.assertTrue(is_test_path("pkg/test/a.py"))
        self.assertTrue(is_test_path("pkg/test_a.py"))
        self.assertTrue(is_test_path("pkg/a_test.py"))
        self.assertTrue(is_test_path("conftest.py"))
        self.assertFalse(is_test_path("pkg/attests/a.py"))  # substring of a folder name
        self.assertFalse(is_test_path("pkg/contests.py"))
        self.assertFalse(is_test_path("pkg/mytest_helper.py"))
        self.assertFalse(is_test_path("tests.py"))  # a file named tests.py is code
        self.assertFalse(is_test_path("src/app.py"))
        self.assertFalse(is_test_path("test_dir/a.py"))
        r = Mutation(fake(1, 1)).run(ctx(["pkg/attests/a.py"]))
        self.assertEqual(r.status, Status.PASS)
        self.assertIn("1 files", r.evidence)

    def test_exclude_globs_configurable(self):
        r = Mutation(fake(0, 0)).run(ctx(["gen/tests/a.py"], params={"exclude_globs": ["gen/tests/*"]}))
        self.assertEqual(r.evidence, "n/a: no changed code")
        r = Mutation(fake(1, 1)).run(ctx(["src/a.py"], params={"exclude_globs": ["gen/tests/*"]}))  # code stays code
        self.assertIn("1 files", r.evidence)
        r = Mutation(fake(0, 0)).run(ctx(["x/test_a.py"], params={"exclude_globs": ["test_*.py"]}))  # basename match
        self.assertEqual(r.evidence, "n/a: no changed code")

    def test_test_glob_does_not_cross_folders(self):
        for path, g in (("test_data/prod.py", "test_*"), ("src/test_x/real.py", "src/test_*"), ("a/test_b/c.py", "test_*.py")):
            with self.subTest(path):
                self.assertFalse(is_test_path(path, [g]))
        self.assertTrue(is_test_path("x/test_a.py", ["test_*.py"]))
        self.assertTrue(is_test_path("src/test_a.py", ["src/test_*"]))
        self.assertTrue(is_test_path("gen/tests/a/b.py", ["gen/tests/*"]))
        r = Mutation(fake(1, 1)).run(ctx(["test_data/prod.py"], params={"exclude_globs": ["test_*"]}))
        self.assertIn("1 files", r.evidence)

    def test_code_kinds(self):
        runner = fake(1, 1)
        c = ctx(["a.py", "b.pyw", "bin/tool", "bin/sh", "bin/none", "bin/late", "docs/x.txt"],
                files={"bin/late": "#!/bin/sh\n# python is mentioned on line two","bin/tool": "#!/usr/bin/env python3\nprint(1)", "bin/sh": "#!/bin/sh\necho", "bin/none": "print(2)"})
        Mutation(runner).run(c)
        self.assertEqual(runner.calls, [["a.py", "b.pyw", "bin/tool"]])

    def test_deleted_files_need_no_report(self):
        runner = fake(0, 0)
        r = Mutation(runner).run(ctx(["old.py"], tree=["keep.py"]))
        self.assertEqual((r.status, r.evidence), (Status.PASS, "n/a: no changed code (1 deleted)"))
        self.assertEqual(runner.calls, [])

    def test_deleted_files_are_dropped_from_the_runner_list(self):
        runner = fake(1, 1)
        Mutation(runner).run(ctx(["old.py", "new.py"], tree=["new.py"]))
        self.assertEqual(runner.calls, [["new.py"]])

    def test_empty_tree_means_unknown_so_files_count(self):
        runner = fake(1, 1)
        Mutation(runner).run(ctx(["old.py"], tree=[]))
        self.assertEqual(runner.calls, [["old.py"]])

    def test_runner_gets_sorted_unique_files(self):
        runner = fake(1, 1)
        Mutation(runner).run(ctx(["b.py", "a.py", "b.py"]))
        self.assertEqual(runner.calls, [["a.py", "b.py"]])

    def test_tool_missing_fails_never_skips(self):
        def boom(c, f, p):
            raise ToolMissing("install mutmut")
        r = Mutation(boom).run(ctx(["a.py"]))
        self.assertEqual((r.status, r.findings, r.evidence), (Status.FAIL, ("install mutmut",), "1 changed Python files"))

    def test_zero_mutants_fails(self):
        r = Mutation(fake(0, 0)).run(ctx(["a.py", "b.py"]))
        self.assertEqual(r.status, Status.FAIL)
        self.assertEqual(r.evidence, "2 changed Python files")

    def test_runner_info_passes_when_nothing_mutable(self):
        def runner(c, f, p):
            return 0, 0, {"mutable_lines": 0, "non_mutable_lines": 2}
        r = Mutation(runner).run(ctx(["a.py"]))
        self.assertEqual((r.status, r.evidence), (Status.PASS, "no mutable lines changed: the tool has no mutation operator for any changed line (2 lines, 1 files)"))


class RunnerInfoTest(unittest.TestCase):
    def test_bad_runner_info_fails_cleanly(self):
        for info in ({"mutable_lines": False}, {"mutable_lines": 0.0}, {"mutable_lines": 0, "error": ""}, {"mutable_lines": 0, "capped": True},
                     {"mutable_lines": 0, "capped": "x"}, None, 0.0, [], "x"):
            with self.subTest(info=info):
                r = Mutation(lambda c, f, p, i=info: (0, 0, i)).run(ctx(["a.py"]))
                self.assertEqual(r.status, Status.FAIL, r)

    def test_runner_info_error_fails_with_mutants(self):
        r = Mutation(lambda c, f, p: (10, 10, {"error": None})).run(ctx(["a.py"]))
        self.assertEqual(r.status, Status.FAIL)


class ReportRunnerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(os.path.realpath(self.tmp.name), "m.json")
        env = mock.patch.dict(os.environ, {"BOTVAERK_MUTATION_REPORT": self.path})  # must be ignored
        env.start()
        self.addCleanup(env.stop)

    def write(self, **d):
        data = {"scope": "changed-lines", "head_sha": SHA, "files": ["a.py"], "mutants": 5, "killed": 5, **d}
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({k: v for k, v in data.items() if v is not ...}, f)

    def run_with(self, changed=("a.py",), params=None, **kw):
        return Mutation().run(ctx(list(changed), params={"report_path": self.path, **(params or {})}, **kw))

    def fails(self, text, **kw):
        r = self.run_with(**kw)
        self.assertEqual(r.status, Status.FAIL, r)
        self.assertIn(text, r.findings[0])
        return r

    def test_ci_report_pass_and_fail(self):
        self.write()
        self.assertEqual(self.run_with().status, Status.PASS)
        self.write(killed=1)
        self.assertEqual(self.run_with().status, Status.FAIL)

    def test_env_var_is_ignored(self):
        self.write()
        r = Mutation().run(ctx(["a.py"]))  # env points at a valid report, params name none
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("no CI report", r.findings[0])
        r = self.run_with(params={"report_path": "/nonexistent/x.json"})  # env does not override the trusted param
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("cannot read", r.findings[0])

    def test_no_report_configured_fails(self):
        r = Mutation().run(ctx(["a.py"]))
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("no CI report: a separate trusted CI job must run the mutation tool", r.findings[0])

    def test_non_text_report_path_param_fails_cleanly(self):
        for v in (5, ["x"], "", True):
            with self.subTest(v=v):
                self.fails("no CI report", params={"report_path": v})

    def test_relative_path_refused(self):
        self.fails("is not absolute", params={"report_path": "out/m.json"})

    def test_report_inside_checkout_refused(self):
        self.fails("inside the checkout", params={"report_path": os.path.join(os.getcwd(), "m.json")})
        self.write()
        self.fails("inside the checkout", checkout_roots=[self.tmp.name])
        self.assertEqual(self.run_with().status, Status.PASS)

    def test_data_root_counts_as_checkout(self):
        from botvaerk_checks import runner
        from botvaerk_checks.config import Config, Profile
        self.write()
        view = runner.TrustedView(ctx(["a.py"], params={"report_path": self.path}), Config({"params": {"build.mutation": {"enabled": True, "report_path": self.path}}}),
                                  Profile(), trusted_dir="/nonexistent-trusted", data_root=self.tmp.name)
        r = Mutation().run(view)
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("inside the checkout", r.findings[0])

    def test_symlinks_refused_both_ways(self):
        self.write()
        link = os.path.join(os.path.realpath(self.tmp.name), "link.json")
        os.symlink(self.path, link)  # a link outside the checkout to a real file
        self.fails("is a symlink", params={"report_path": link})
        target = os.path.join(os.getcwd(), "reqa_target.json")
        inside_link = os.path.join(os.path.realpath(self.tmp.name), "in.json")
        with open(target, "w") as f:
            f.write(Path(self.path).read_text())
        self.addCleanup(os.remove, target)
        os.symlink(target, inside_link)  # a link outside that points INTO the checkout
        self.fails("is a symlink", params={"report_path": inside_link})
        # a directory symlink that leads into the checkout resolves to a checkout path
        d = os.path.join(os.path.realpath(self.tmp.name), "dir")
        os.symlink(os.getcwd(), d)
        self.fails("inside the checkout", params={"report_path": os.path.join(d, "reqa_target.json")})

    def test_trusted_dir_counts_as_checkout(self):
        self.write()
        c = ctx(["a.py"], params={"report_path": self.path})
        c.trusted_dir = os.path.dirname(self.path)
        r = Mutation().run(c)
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("inside the checkout", r.findings[0])

    def test_report_committed_in_the_pr_refused(self):
        self.write()
        self.fails("the PR commits a mutation report (mutation-report.json)", tree=["mutation-report.json", "a.py"])
        self.fails("the PR commits a mutation report (sub/mutation-report.json)", tree=["sub/mutation-report.json", "a.py"])
        self.fails("the PR commits a mutation report", files={"mutation-report.json": "{}"})

    def test_missing_or_unreadable_report(self):
        self.fails("cannot read the CI mutation report")
        os.mkdir(self.path)
        self.fails("cannot read the CI mutation report")

    def test_report_for_another_head_refused(self):
        self.write(head_sha="b" * 40)
        self.fails("is for head_sha 'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb', this PR head is")
        self.write(head_sha=...)
        self.fails("head_sha None")

    def test_unknown_head_refused(self):
        self.write(head_sha=None)
        r = Mutation().run(FixtureContext({"changed_files": ["a.py"], "config": {"params": {"build.mutation": {"enabled": True, "report_path": self.path}}}}))
        self.assertEqual(r.status, Status.FAIL)

    def test_report_must_list_covered_files(self):
        self.write(files=...)
        self.fails('needs "files"')
        self.write(files="a.py")
        self.fails('needs "files"')
        self.write(files=[1])
        self.fails('needs "files"')

    def test_report_must_cover_every_changed_file(self):
        self.write(files=["zzz.py"])
        self.fails("does not cover changed files: a.py")
        self.write(files=["a.py"])
        self.fails("does not cover changed files: b.py", changed=("a.py", "b.py"))
        self.write(files=["a.py", "b.py", "extra.py"])
        self.assertEqual(self.run_with(changed=("a.py", "b.py")).status, Status.PASS)

    def test_deleted_and_test_files_need_not_be_covered(self):
        self.write(files=["a.py"])
        r = self.run_with(changed=("a.py", "gone.py", "tests/test_a.py"), tree=["a.py", "tests/test_a.py"])
        self.assertEqual(r.status, Status.PASS)

    def test_whole_repo_scope_rejected(self):
        self.write(scope="all")
        self.fails('"scope": "changed-lines"')

    def test_malformed_reports_fail(self):
        for text in ("{nope", "[]", "5", "null", json.dumps({"scope": "changed-lines"})):
            with self.subTest(text=text):
                with open(self.path, "w", encoding="utf-8") as f:
                    f.write(text)
                self.fails("is not valid JSON of the form")

    def test_impossible_counts_fail(self):
        for kw in ({"mutants": 1, "killed": 2}, {"mutants": "5", "killed": 1}, {"mutants": True, "killed": True},
                   {"mutants": 1.0, "killed": 1.0}, {"mutants": -1, "killed": -2}, {"mutants": 5, "killed": -1}):
            with self.subTest(kw=kw):
                self.write(**kw)
                self.fails("impossible counts")

    def test_zero_counts_are_valid_numbers_but_no_mutants_fails(self):
        self.write(mutants=0, killed=0)
        self.fails("no mutants were generated")

    def test_docstring_only_passes(self):
        self.write(mutants=0, killed=0, mutable_lines=0, non_mutable_lines=3, total_candidates=0)
        r = self.run_with()
        self.assertEqual(r.status, Status.PASS)
        self.assertEqual(r.evidence, "no mutable lines changed: the tool has no mutation operator for any changed line (3 lines, 1 files)")

    def test_comment_only_passes(self):
        self.write(mutants=0, killed=0, mutable_lines=0, non_mutable_lines=1)
        self.assertEqual(self.run_with().status, Status.PASS)
        self.write(mutants=0, killed=0, mutable_lines=0)  # count of non-mutable lines is optional
        r = self.run_with()
        self.assertEqual(r.status, Status.PASS)
        self.assertEqual(r.evidence, "no mutable lines changed: the tool has no mutation operator for any changed line (1 files)")  # mutants 0 / mutable_lines 0, no count

    def test_zero_non_mutable_lines_is_still_counted(self):
        self.write(mutants=0, killed=0, mutable_lines=0, non_mutable_lines=0)
        r = self.run_with()
        self.assertEqual(r.status, Status.PASS)
        self.assertEqual(r.evidence, "no mutable lines changed: the tool has no mutation operator for any changed line (0 lines, 1 files)")

    def test_zero_mutants_but_code_changed_fails(self):
        self.write(mutants=0, killed=0, mutable_lines=2, non_mutable_lines=1, total_candidates=0)
        self.fails("2 changed lines can be mutated but the tool generated no mutants")

    def test_zero_mutants_without_mutable_lines_field_fails(self):
        self.write(mutants=0, killed=0, total_candidates=0)
        self.fails("needs mutable_lines")

    def test_mutable_lines_zero_but_candidates_listed_fails(self):
        self.write(mutants=0, killed=0, mutable_lines=0, total_candidates=4)
        self.fails("lists mutation candidates")

    def test_invalid_line_counts_fail(self):
        for kw in ({"mutable_lines": -1}, {"mutable_lines": "0"}, {"mutable_lines": True}, {"mutable_lines": None}, {"mutable_lines": 0, "non_mutable_lines": 1.5}):
            with self.subTest(kw=kw):
                self.write(mutants=0, killed=0, **kw)
                self.fails("invalid")

    def test_tool_error_report_fails(self):
        self.write(mutants=0, killed=0, mutable_lines=0, error="baseline tests are red")
        self.fails("the mutation tool reported an error")

    def test_error_key_fails_whatever_its_value(self):
        for v in ("", None, False, 0, {}, [], "x"):
            for mutants in (0, 5):
                with self.subTest(v=v, mutants=mutants):
                    self.write(mutants=mutants, killed=mutants, mutable_lines=0, error=v)
                    self.fails("the mutation tool reported an error")

    def test_invalid_mutable_lines_fails_even_with_mutants(self):
        self.write(mutants=10, killed=8, mutable_lines=None)
        self.fails("invalid mutable_lines")

    def test_capped_with_no_mutants_fails(self):
        self.write(mutants=0, killed=0, mutable_lines=0, capped=True)
        self.fails("capped but generated no mutants")

    def test_capped_with_mutants_is_judged_by_score(self):
        self.write(mutants=10, killed=8, capped=True)
        self.assertEqual(self.run_with().status, Status.PASS)

    def test_invalid_capped_fails(self):
        self.write(mutants=5, killed=5, capped="yes")
        self.fails("invalid capped")

    def test_tool_error_runner_fails(self):
        def boom(c, f, p):
            raise ToolMissing("mutation tool crashed")
        r = Mutation(boom).run(ctx(["a.py"]))
        self.assertEqual((r.status, r.findings[0]), (Status.FAIL, "mutation tool crashed"))

    def test_missing_report_fails(self):
        self.fails("cannot read the CI mutation report")

    def test_mutable_lines_do_not_change_the_score(self):
        self.write(mutants=10, killed=7, mutable_lines=10)
        self.fails("below 80%")
        self.write(mutants=10, killed=8, mutable_lines=10)
        self.assertEqual(self.run_with().status, Status.PASS)

    def test_report_runner_direct(self):
        with self.assertRaises(ToolMissing):
            report_runner(ctx([]), ["a.py"], {})

    def test_inert_unless_enabled(self):
        for params in (None, {"enabled": False}, {"enabled": "true"}, {"enabled": 1}):
            with self.subTest(params=params):
                c = FixtureContext({"changed_files": ["a.py"], "head_sha": SHA, "config": {"params": {"build.mutation": params}} if params is not None else {}})
                r = Mutation(fake(0, 0)).run(c)
                self.assertEqual(r.status, Status.SKIP)
                self.assertIn("build.mutation is not enabled: set params enabled: true", r.findings[0])


class IdentityTest(unittest.TestCase):
    def test_identity(self):
        m = Mutation()
        self.assertEqual((m.id, m.stage, m.owner), ("build.mutation", "build", "qa"))
        self.assertEqual(m.events, frozenset({"pr", "local"}))
        self.assertEqual(m.requires, frozenset({"changed_files"}))

    def test_param_error_is_reported_under_params(self):
        r = Mutation(fake(1, 1)).run(ctx(["a.py"], params={"threshold": 0}))
        self.assertEqual((r.evidence, r.findings), ("params", ("params threshold must be a whole number from 1 to 100, got 0",)))

    def test_extension_decides_before_shebang(self):
        runner = fake(1, 1)
        Mutation(runner).run(ctx(["docs/x.txt", "a.py"], files={"docs/x.txt": "#!/usr/bin/python\n"}))
        self.assertEqual(runner.calls, [["a.py"]])

    def test_absolute_message_and_counts_message(self):
        r = Mutation(fake(1, 1)).run(ctx(["a.py"]))
        self.assertEqual(r.evidence, "1/1 mutants killed = 100.0%, threshold 80%, 1 files")


class EmptyContextTest(unittest.TestCase):
    def test_empty_context_passes_na(self):
        self.assertEqual(Mutation().run(FixtureContext({"config": {"params": {"build.mutation": {"enabled": True}}}})).evidence, "n/a: no changed code")


if __name__ == "__main__":
    unittest.main()
