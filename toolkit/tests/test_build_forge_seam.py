import json
import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_forge_seam import ALLOWLIST, WORDS_ALLOWLIST, ForgeSeam, reasons, words
from botvaerk_checks.config import Config
from botvaerk_checks.context.fixture import FixtureContext

CLEAN = "import json\nprint('hi')\n"
GH_IMPORT = "from botvaerk_gate.gh_rest import GhApi\n"
GH_CLI = "import subprocess\nsubprocess.run(['gh', 'api', 'x'])\n"
HOST = "BASE = 'https://" + "api" + ".github.com/'\n"


def run_raw(text, files=None):
    files = dict(files or {}, **{ALLOWLIST: text})
    return ForgeSeam().run(FixtureContext({"tree": list(files), "files": files}))


def run(files, allow=None):
    files = dict(files)
    if allow is not None:
        files[ALLOWLIST] = json.dumps({p: "Not migrated yet." for p in allow})
    return ForgeSeam().run(FixtureContext({"tree": list(files), "files": files}))


class ForgeSeamTest(unittest.TestCase):
    def test_clean_repo_passes(self):
        self.assertEqual(run({"scripts/a.py": CLEAN}).status, Status.PASS)

    def test_new_offender_fails_for_each_kind(self):
        for src in (GH_IMPORT, "import gh_rest\n", "from . import gh_rest\n", GH_CLI, HOST, "def f(gh='gh'): pass\n"):
            r = run({"scripts/new.py": src}, allow=[])
            self.assertEqual(r.status, Status.FAIL, src)
            self.assertIn("scripts/new.py", r.findings[0])

    def test_string_forms_fail(self):
        gh, rest = "g" + "h", "g" + "h_rest"
        for src in (f"import subprocess\nsubprocess.run('{gh} api x', shell=True)\n",
                    f"import os\nos.system('{gh} pr list')\n",
                    f"import os\nos.popen('curl x | {gh} api y')\n",
                    f"x = f'cd {{d}} && {gh} pr view {{n}}'\n",
                    f"import importlib\nimportlib.import_module('botvaerk_gate.{rest}')\n",
                    f"m = __import__('botvaerk_gate.{rest}')\n",
                    f"import importlib.util\nimportlib.util.spec_from_file_location('m', 'toolkit/botvaerk_gate/{rest}.py')\n"):
            r = run({"scripts/new.py": src}, allow=[])
            self.assertEqual(r.status, Status.FAIL, src)

    def test_prose_and_lookalikes_pass(self):
        gh = "g" + "h"
        src = (f'"""{gh} is great; run {gh} pr list"""\n# {gh} api x\nx = "ghost"\ny = "high"\nz = "{gh}"\n'
               "import importlib\nimportlib.import_module('json')\nw = 'ghost writer; ghost town'\n")
        self.assertEqual(run({"scripts/ok.py": src}, allow=[]).status, Status.PASS)

    def test_allowlisted_offender_passes(self):
        self.assertEqual(run({"scripts/old.py": GH_CLI}, allow=["scripts/old.py"]).status, Status.PASS)

    def test_stale_entry_fails(self):
        r = run({"scripts/old.py": CLEAN}, allow=["scripts/old.py"])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("remove the line", r.findings[0])

    def test_entry_for_missing_file_is_stale(self):
        self.assertEqual(run({"scripts/a.py": CLEAN}, allow=["scripts/gone.py"]).status, Status.FAIL)

    def test_forge_package_is_exempt_and_cannot_be_listed(self):
        files = {"toolkit/botvaerk_forge/github.py": GH_CLI + HOST + GH_IMPORT}
        self.assertEqual(run(files, allow=[]).status, Status.PASS)
        self.assertEqual(run(files, allow=["toolkit/botvaerk_forge/github.py"]).status, Status.FAIL)

    def test_tests_docstrings_and_comments_are_ignored(self):
        files = {"toolkit/tests/test_x.py": GH_CLI, "scripts/test_y.py": GH_CLI,
                 "scripts/doc.py": '"""Run `gh pr merge` against ' + "api" + '.github.com."""\n# gh_rest\nx = 1\n',
                 "scripts/cmd.py": "args = ['gh']\nprint(['git', 'gh'])\n"}
        self.assertEqual(run(files, allow=[]).status, Status.PASS)

    def test_the_guards_host_file_and_only_that_one_may_call_the_host(self):
        guard = "plugins/botvaerk-guard/hooks/"
        self.assertEqual(run({guard + "forge_github.py": GH_CLI}, allow=[]).status, Status.PASS)
        for path in (guard + "content_guard.py", "scripts/forge_github.py"):
            self.assertEqual(run({path: GH_CLI}, allow=[]).status, Status.FAIL, path)

    def test_plug_in_internals_are_not_imported_from_outside(self):
        for src in ("import botvaerk_forge.client\n", "from botvaerk_forge.github import HttpApi\n",
                    "from botvaerk_forge import app_token\n",
                    "import importlib\nimportlib.import_module('botvaerk_forge.client')\n",
                    "import botvaerk_forge\nbotvaerk_forge.github.HttpApi\n",
                    "import botvaerk_forge as bf\nbf.client.GhApi()\n",
                    "import importlib.util as u\nu.spec_from_file_location('m', 'toolkit/botvaerk_forge/github.py')\n",
                    "import os, runpy\nrunpy.run_path(os.path.join(ROOT, 'botvaerk_forge', 'app_token.py'))\n",
                    "from importlib.machinery import SourceFileLoader\nSourceFileLoader('m', f'{d}/botvaerk_forge/client.py')\n"):
            self.assertEqual(run({"toolkit/x.py": src}, allow=[]).status, Status.FAIL, src)
        fine = ("from botvaerk_forge import open_forge\nfrom botvaerk_forge.fake import FakeForge\nimport x.github\nimport botvaerk_forge\n"
                "botvaerk_forge.open_forge()\nx.github.y\nrunpy.run_path('botvaerk_forge/base.py')\n")
        self.assertEqual(run({"toolkit/x.py": fine}, allow=[]).status, Status.PASS)

    def test_github_rest_paths_are_found_and_lookalikes_pass(self):
        for text in ('"repos/o/r"', '"/repos/o/r/pulls"', 'f"repos/{repo}/issues"', '"repos/" + r', 'f"orgs/{org}/members"',
                     '"{repo}/issues?state=open"', 'f"{self.repo}/pulls/{n}"', 'f"{base}/repos/{r}"', '"/orgs/acme"'):
            r = run({"scripts/new.py": f"x = {text}\n"}, allow=[])
            self.assertIn("GitHub API path", " ".join(r.findings), text)
        for text in ('f"https://github.com/{repo}/issues/1"', '"see the repos/ folder of it"', '"myrepos/x"', '"repositories"',
                     '"a/repos/b"', '"(^|/)(repos/[^/]+)/merges$"', 'f"{repo_dir}/src/x"', '"issues/comments"', '"docs/orgs.md"'):
            self.assertEqual(run({"scripts/ok.py": f"x = {text}\n"}, allow=[]).status, Status.PASS, text)

    def test_a_line_for_a_named_file_is_not_stale(self):
        for path in ("plugins/botvaerk-guard/hooks/forge_github.py",):
            self.assertEqual(run({path: "x = 1\n"}, allow=[path]).status, Status.PASS, path)

    def test_non_python_files_are_ignored(self):
        self.assertEqual(run({".github/workflows/x.yml": "gh api repos/o/r"}, allow=[]).status, Status.PASS)

    def test_missing_allowlist_is_empty(self):
        self.assertEqual(run({"scripts/a.py": GH_CLI}).status, Status.FAIL)

    def test_bad_allowlist_fails(self):
        for bad in ("{nope", "[]", '["scripts/old.py"]', "1", "null"):
            self.assertEqual(run_raw(bad).status, Status.FAIL, bad)

    def test_missing_or_short_reason_fails(self):
        for why in ("", "   ", "later", "  later    ", None, 1234567890, ["Not migrated yet."], {"a": "b"}):
            r = run_raw(json.dumps({"scripts/old.py": why}), {"scripts/old.py": GH_CLI})
            self.assertEqual(r.status, Status.FAIL, why)
            self.assertIn("needs a reason", r.findings[0])

    def test_duplicate_entry_fails(self):
        r = run_raw('{"scripts/old.py": "Not migrated yet.", "scripts/old.py": "Not migrated yet."}',
                    {"scripts/old.py": GH_CLI})
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("listed twice", r.findings[0])

    def test_skip_without_tree(self):
        self.assertEqual(ForgeSeam().run(FixtureContext()).status, Status.SKIP)

    def test_unparseable_file_is_not_an_offender(self):
        self.assertEqual(reasons("def ("), [])


def run_words(files, allow=None, param=True):
    files = dict(files)
    if allow is not None:
        files[WORDS_ALLOWLIST] = json.dumps({p: "Judged as it is today." for p in allow})
    ctx = FixtureContext({"tree": list(files), "files": files})
    ctx.config = Config({"params": {"build.forge-seam": {"core_words": param}}})
    return ForgeSeam().run(ctx)


class CoreWordsTest(unittest.TestCase):
    HUB = "git" + "hub"

    def test_names_of_the_host_in_code_fail(self):
        up, web = self.HUB.upper(), self.HUB + ".com"
        for src in (f"x = '{up}_TOKEN'\n", f"x = f'set {up}_{{n}}'\n", f"{up}_X = 1\n", f"x = env.{up}_Y\n", f"f({up}_Z=1)\n",
                    f"u = 'https://{web}/o/r'\n", f"r = r'{self.HUB}\\.com/x'\n", f"u = 'https://api.{self.HUB}.example'\n",
                    "print('::error::no')\n", "print(f'::warning title=t::{x}')\n", "m = '::add-mask::x'\n",
                    "print('::group::g')\n", "print('::debug::d')\n", "print('::set-output name=a::b')\n",
                    "x = b'::error::no'\n", f"x = b'{up}_TOKEN'\n"):
            self.assertTrue(words(src), src)
            self.assertEqual(run_words({"scripts/a.py": src}).status, Status.FAIL, src)

    def test_comments_docstrings_help_texts_and_own_links_pass(self):
        up, web = self.HUB.upper(), self.HUB + ".com"
        src = (f'"""Reads {up}_TOKEN from {web}."""\n# {up}_TOKEN ::error::\n'
               f'ap.add_argument("--x", help="default ${up}_X")\nArgumentParser(description="{web}", epilog="::error::")\n'
               f'x = "see https://{web}/duroflex/botvaerk/blob/main/docs/forge-seam.md#x"\n'
               f'y = "{self.HUB}-actions[bot] and .{self.HUB}/workflows on GitHub"\n')
        self.assertEqual(words(src), [])
        self.assertTrue(words(f'x = "https://{web}/other/repo/blob/main/a.md"\n'))

    def test_a_file_of_checks_for_one_host_is_not_judged(self):
        up = self.HUB.upper()
        one = f"class A:\n    id = 'a'\n    forge = '{self.HUB}'\n    x = '{up}_X'\n"
        self.assertEqual(words(one), [])
        self.assertTrue(words(one + "class B:\n    id = 'b'\n"))
        self.assertTrue(words(f"class A:\n    forge = '{self.HUB}'\n    x = '{up}_X'\n"))

    def test_off_unless_the_project_asks(self):
        files = {"scripts/a.py": "print('::error::no')\n"}
        self.assertEqual(run(files).status, Status.PASS)
        self.assertEqual(run_words(files, param=False).status, Status.PASS)
        self.assertEqual(run_words(files, param="yes").status, Status.FAIL)

    def test_its_own_list_excuses_and_only_shrinks(self):
        files = {"scripts/a.py": "print('::error::no')\n"}
        self.assertEqual(run_words(files, allow=["scripts/a.py"]).status, Status.PASS)
        self.assertEqual(run_words({"scripts/a.py": CLEAN}, allow=["scripts/a.py"]).status, Status.FAIL)


class RepoAllowlistTest(unittest.TestCase):
    def test_repo_passes_its_own_check(self):
        import os
        import subprocess
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        tree = subprocess.run(["git", "ls-files"], cwd=root, capture_output=True, text=True).stdout.split()
        if not tree:
            self.skipTest("not a git checkout")

        def read(p):
            try:
                with open(os.path.join(root, p), encoding="utf-8") as f:
                    return f.read()
            except OSError:
                return None
        ctx = FixtureContext({"tree": tree})
        ctx.read = read
        ctx.config = Config.load(os.path.join(root, ".botvaerk", "config.json"))
        r = ForgeSeam().run(ctx)
        self.assertEqual(r.status, Status.PASS, r.findings)


if __name__ == "__main__":
    unittest.main()
