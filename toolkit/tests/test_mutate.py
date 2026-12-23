import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest

import botvaerk_mutate as mutate
from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_mutation import Mutation
from tests.test_build_mutation import ctx

CALC = "def add(a, b):\n    return a + b\n"
TEST = "import unittest\nfrom calc import add\n\n\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n"


class Operators(unittest.TestCase):
    def mutated(self, source):
        return [m["source"].strip() for m in mutate.analyse("a.py", source, {1})[1]]

    def test_augmented_assignment(self):
        for op, new in (("+=", "-="), ("-=", "+="), ("*=", "/="), ("/=", "*="), ("//=", "*="), ("%=", "*="), ("**=", "*="),
                        ("@=", "+="), ("|=", "&="), ("&=", "|="), ("^=", "&="), ("<<=", ">>="), (">>=", "<<=")):
            with self.subTest(op=op):
                self.assertEqual(self.mutated(f"x {op} y"), [f"x {new} y"])

    def test_mult_and_div(self):
        for op, new in (("*", "/"), ("/", "*"), ("//", "*"), ("+", "-"), ("-", "+")):
            with self.subTest(op=op):
                self.assertEqual(self.mutated(f"x = a {op} b"), [f"x = a {new} b"])

    def test_number_constants_outside_compares(self):
        for old, new in (("5", "6"), ("-1", "-2"), ("1.5", "2.5"), ("2j", "(1+2j)"), ("1e+100", "0")):
            with self.subTest(old=old):
                self.assertEqual(self.mutated(f"x = {old}"), [f"x = {new}"])

    def test_constant_in_compare_is_not_mutated_twice(self):
        self.assertEqual(sorted(self.mutated("a < 5")), sorted(["a >= 5", "a <= 5", "a < 6", "a < 4"]))

    def test_older_operators(self):
        self.assertEqual(self.mutated("x = a and b"), ["x = a or b"])
        self.assertEqual(self.mutated("x = True"), ["x = False"])
        self.assertEqual(self.mutated("x = [not a]"), ["x = [a]"])
        self.assertEqual(self.mutated("x = not a"), ["x = a"])
        self.assertEqual(self.mutated("x = a if b else c"), ["x = a if not b else c"])

    def test_string_change_is_non_mutable(self):
        self.assertEqual(mutate.analyse("a.py", 'x = "new text"\n', {1}), (set(), []))

    def test_only_the_condition_of_an_if_counts(self):
        source = 'if (a and\n        b):\n    x = "s"\n'
        self.assertEqual(mutate.analyse("a.py", source, {3}), (set(), []))
        self.assertEqual(mutate.analyse("a.py", source, {2})[0], {2})


class Run(unittest.TestCase):
    """End to end on a small git repo: the report goes through the judge."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = os.path.join(tmp.name, "repo")
        self.out = os.path.join(tmp.name, "out", "report.json")
        os.mkdir(self.repo)
        self.git("init", "-q")
        self.base = self.commit({"calc.py": CALC, "test_calc.py": TEST})

    def git(self, *args):
        cmd = ["git", "-C", self.repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", *args]
        return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, files):
        for name, text in files.items():
            with open(os.path.join(self.repo, name), "w", encoding="utf-8") as f:
                f.write(text)
        self.git("add", *files)
        self.git("commit", "-qm", "c")
        return self.git("rev-parse", "HEAD")

    def tool(self, head, *extra):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = mutate.main(["--repo", self.repo, "--base", self.base, "--head", head, "--out", self.out, *extra])
        return code, err.getvalue()

    def judge(self, head, *extra):
        self.assertEqual(self.tool(head, *extra), (0, ""))
        with open(self.out, encoding="utf-8") as f:
            report = json.load(f)
        c = ctx(report["files"], params={"report_path": self.out}, head_sha=head, tree=report["files"])
        return report, Mutation().run(c)

    def test_docstring_only_change_has_no_mutable_lines(self):
        head = self.commit({"calc.py": CALC.replace("b):\n", 'b):\n    """Sum."""\n')})
        report, result = self.judge(head, "--test-cmd", "false")  # no mutant: the tests never run
        self.assertEqual((report["files"], report["mutants"], report["mutable_lines"], report["non_mutable_lines"]),
                         (["calc.py"], 0, 0, 1))
        self.assertEqual(result.status, Status.PASS, result.findings)

    def test_killed_mutants_pass_and_test_files_are_left_out(self):
        head = self.commit({"calc.py": CALC.replace("a + b", "b + a"), "test_calc.py": TEST + "\n"})
        report, result = self.judge(head)
        self.assertEqual((report["files"], report["mutants"], report["killed"], report["mutable_lines"]), (["calc.py"], 2, 2, 1))
        self.assertEqual(result.status, Status.PASS, result.findings)
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=no"), "")

    def test_survivor_fails_the_judge(self):
        head = self.commit({"calc.py": CALC + "\n\nLIMIT = 3\n"})
        report, result = self.judge(head, "--test-cmd", "python3 -m unittest test_{file}")
        self.assertEqual(report["survivors"], ["calc.py:5 num-const"])
        self.assertEqual(result.status, Status.FAIL)

    def test_unparsable_file_is_an_error_in_the_report(self):
        head = self.commit({"calc.py": "def (:\n"})
        report, result = self.judge(head)
        self.assertIn("calc.py cannot be parsed", report["error"])
        self.assertEqual(result.status, Status.FAIL)

    def test_red_or_empty_baseline_writes_no_report(self):
        head = self.commit({"calc.py": CALC.replace("a + b", "b + a")})
        for cmd in ("false", "echo Ran 0 tests in 0.0s"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.tool(head, "--test-cmd", cmd)[0], 3)
                self.assertFalse(os.path.exists(self.out))

    def test_caps_are_reported(self):
        head = self.commit({"calc.py": CALC.replace("a + b", "b + a")})
        report, _ = self.judge(head, "--max-mutants", "1")
        self.assertEqual((report["mutants"], report["total_candidates"], report["capped"]), (1, 2, True))
        report, result = self.judge(head, "--max-seconds", "0", "--test-cmd", "true")
        self.assertEqual((report["mutants"], report["killed"], report["capped"]), (0, 0, True))
        self.assertEqual(result.status, Status.FAIL)

    def test_a_mutant_cut_off_by_the_time_cap_is_not_a_kill(self):
        head = self.commit({"calc.py": CALC.replace("a + b", "b + a")})
        report, _ = self.judge(head, "--max-seconds", "2", "--test-cmd", "sh -c 'grep -q \"b + a\" calc.py || sleep 30'")
        self.assertEqual((report["mutants"], report["killed"], report["capped"]), (0, 0, True))

    def test_extensionless_python_script_is_mutated(self):
        head = self.commit({"tool": "#!/usr/bin/env python3\nN = 1\n", "notes": "N = 1\n"})
        report, _ = self.judge(head, "--test-cmd", "true")
        self.assertEqual((report["files"], report["survivors"]), (["tool"], ["tool:2 num-const"]))

    def test_usage_errors(self):
        self.assertEqual(self.tool("nope")[0], 2)
        self.out = "report.json"
        self.assertEqual(self.tool(self.base)[0], 2)


if __name__ == "__main__":
    unittest.main()
