import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest

from botvaerk_checks import areas, runner
from botvaerk_checks.context.local import LocalContext

OWNERS = """# area: code
/src/ @own
# area: web
/web/ @own
# area: docs (shared)
/docs/ @own
"""


class AreasTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.join(tmp.name, "repo")
        os.mkdir(self.root)
        self.git("init", "-q", "-b", "work")
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@example.com")
        self.commit("base.txt")  # no parent: never counted
        self.commit("src/a", "src/b")  # one area
        self.commit("src/c", "docs/x")  # one area, shared ignored
        self.commit("docs/y")  # shared only
        self.commit("src/d", "src/e", "web/f")  # crossing
        self.commit("other")  # no owned file: left out
        self.write("CODEOWNERS", OWNERS)  # a draft map in the working tree, never committed

    def git(self, *args, cwd=None):
        subprocess.run(["git", *args], cwd=cwd or self.root, check=True, capture_output=True)

    def write(self, path, text):
        full = os.path.join(self.root, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(text)

    def commit(self, *paths):
        for p in paths:
            self.write(p, p)
        self.git("add", *paths)
        self.git("commit", "-q", "-m", "c")

    def cli(self, *args, cwd=None):
        old = os.getcwd()
        os.chdir(cwd or self.root)
        out, err = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = runner.main(["areas", *args])
        finally:
            os.chdir(old)
        return code, out.getvalue(), err.getvalue()

    def test_list(self):
        code, out, _ = self.cli("list")
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), ["code: 5 files, /src/", "web: 1 files, /web/", "docs (shared): 2 files, /docs/"])

    def test_of(self):
        _, out, _ = self.cli("of", "src/a", "docs/x", "other")
        self.assertEqual(out.splitlines(), ["src/a code", "docs/x docs shared", "other unowned"])
        _, out, _ = self.cli("of", "a", cwd=os.path.join(self.root, "src"))
        self.assertEqual(out, "a code\n")
        self.assertEqual(self.cli("of", "../x")[0], 2)

    def test_fit_numbers(self):
        code, out, _ = self.cli("fit", "--ref", "work", "--format", "json")
        r = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual((r["changes"], r["one_area"], r["shared_only"], r["crossing"], r["left_out"]), (4, 2, 1, 1, 1))
        self.assertEqual((r["one_area_percent"], r["fit_percent"]), (50.0, 75.0))
        self.assertEqual(r["crossing_areas"], [["code + web", 1]])
        self.assertEqual(r["crossing_files"], [["web/f", 1]])
        self.assertEqual(r["unowned_files"], 2)  # base.txt and other

    def test_fit_min_and_last(self):
        self.assertEqual(self.cli("fit", "--ref", "work", "--min", "75")[0], 0)
        code, out, _ = self.cli("fit", "--ref", "work", "--min", "76")
        self.assertEqual(code, 1)
        self.assertIn("fit (one area or shared only): 75.0%", out)
        _, out, _ = self.cli("fit", "--ref", "work", "--last", "2", "--format", "json")
        self.assertEqual(json.loads(out)["changes"], 1)
        self.assertEqual(self.cli("fit", "--ref", "work", "--last", "1", "--min", "1")[0], 1)  # nothing counted

    def test_fit_bad_ref(self):
        code, _, err = self.cli("fit")
        self.assertEqual(code, 2)
        self.assertIn("error:", err)

    def test_fit_ref_starting_with_dash_is_rejected(self):
        target = os.path.join(os.path.dirname(self.root), "x")
        code, _, err = self.cli("fit", f"--ref=--output={target}")
        self.assertEqual(code, 2)
        self.assertIn("error:", err)
        self.assertFalse(os.path.exists(target))

    def fit_last(self):
        return json.loads(self.cli("fit", "--ref", "work", "--last", "1", "--format", "json")[1])

    def test_fit_merge_counts_once_along_first_parent(self):
        self.git("checkout", "-q", "-b", "side")
        self.commit("src/m1")
        self.commit("src/m2")
        self.git("checkout", "-q", "work")
        self.git("merge", "-q", "--no-ff", "-m", "merge", "side")
        r = self.fit_last()
        self.assertEqual((r["changes"], r["one_area"]), (1, 1))
        r = json.loads(self.cli("fit", "--ref", "work", "--format", "json")[1])
        self.assertEqual((r["changes"], r["one_area"]), (5, 3))  # the two side commits are not counted apart

    def test_fit_counts_only_the_new_path_of_a_rename(self):
        self.git("mv", "web/f", "src/f")
        self.git("commit", "-q", "-m", "c")
        r = self.fit_last()
        self.assertEqual((r["changes"], r["one_area"], r["crossing"]), (1, 1, 0))

    def test_fit_leaves_out_deleted_files(self):
        self.git("rm", "-q", "web/f")
        self.commit("src/g")
        r = self.fit_last()
        self.assertEqual((r["changes"], r["one_area"], r["crossing"]), (1, 1, 0))

    def test_claim_set_show_clear(self):
        self.assertEqual(self.cli("claim")[1], "no area claimed\n")
        self.assertEqual(self.cli("claim", "web")[0], 0)
        self.assertEqual(self.cli("claim")[1], "web\n")
        self.assertEqual(areas.read_claim(self.root), "web")
        self.assertEqual(LocalContext(cwd=self.root).area_claim, "web")
        self.assertEqual(self.cli("claim", "--clear")[0], 0)
        self.assertIsNone(areas.read_claim(self.root))
        self.assertEqual(self.cli("claim", "--clear")[0], 0)

    def test_claim_is_per_worktree(self):
        other = os.path.join(os.path.dirname(self.root), "other")
        self.git("worktree", "add", "-q", "-b", "other", other)
        self.cli("claim", "code")
        self.assertIsNone(areas.read_claim(other))

    def test_claim_invalid_or_shared(self):
        for name, text in (("nope", "unknown area"), ("docs", "shared area")):
            code, _, err = self.cli("claim", name)
            self.assertEqual(code, 2)
            self.assertIn(text, err)
        self.assertIsNone(areas.read_claim(self.root))

    def test_no_codeowners(self):
        os.remove(os.path.join(self.root, "CODEOWNERS"))
        code, _, err = self.cli("list")
        self.assertEqual(code, 2)
        self.assertIn("no CODEOWNERS", err)
