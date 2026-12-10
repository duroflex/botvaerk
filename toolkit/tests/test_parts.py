import unittest

from botvaerk_checks import parts as parts_pkg
from botvaerk_checks.root import FsRoot, MemoryRoot

SHA = "a" * 40
SHA2 = "b" * 40
CHECK = '''
from botvaerk_checks.api import Result, Status
class C:
    id = "project.ok"; stage = "any"; owner = "developer"; events = frozenset({"pr"}); requires = frozenset()
    def run(self, ctx): return Result(self.id, Status.PASS)
CHECKS = [C()]
'''
FILES = {
    "docs/a.md": "x",
    ".botvaerk/profile.md": "## Filled\ntext\n## Empty\n",
    ".claude/skills/s/SKILL.md": "---\nname: s\ndescription: d\n---\nbody",
    ".claude/skills/bad/SKILL.md": "---\nname: other\n---\n",
    ".botvaerk/checks/ok.py": CHECK,
    ".botvaerk/checks/badid.py": CHECK.replace("project.ok", "build.ok"),
    ".botvaerk/checks/crash.py": CHECK.replace("return Result(self.id, Status.PASS)", "raise KeyError('x')"),
    ".botvaerk/checks/broken.py": "def (:",
    ".botvaerk/checks/empty.py": "X = 1",
    ".botvaerk/checks/skip.py": CHECK.replace("Status.PASS", "Status.SKIP"),
    ".github/workflows/a.yml": f"jobs:\n  x:\n    uses: o/r/.github/workflows/w.yml@{SHA}\n",
    ".github/workflows/b.yml": f"jobs:\n  y:\n    uses: o/r/.github/workflows/w.yml@{SHA2} # v2\n",
    ".github/workflows/tag.yml": "jobs:\n  y:\n    uses: o/r/.github/workflows/w.yml@v1\n",
    ".github/CODEOWNERS": "# comment\n/.github/workflows/ @duroflex @other  # trailing\n/.botvaerk/ @someone\n# /docs/ @duroflex\n",
    ".github/workflows/ci.yml": "jobs:\n  unit:\n    runs-on: x\n  e2e:\n    runs-on: x\n",
}
USES = "o/r/.github/workflows/w.yml"


def run(kind, part, root=None, **kw):
    mod = parts_pkg.registry()[kind]
    return mod.validate({"kind": kind, **part}, root or MemoryRoot(FILES, **kw))


class PartsTest(unittest.TestCase):
    def test_registry_discovers_all_kinds(self):
        self.assertEqual(set(parts_pkg.registry()), {"file", "profile-section", "skill", "check-module",
                                                     "workflow-pin", "test-job", "required-status-check", "codeowners"})

    def test_file(self):
        self.assertEqual(run("file", {"path": "docs/a.md"}), [])
        self.assertEqual(run("file", {"path": "docs"}), [])
        self.assertTrue(run("file", {"path": "docs/nope.md"}))

    def test_codeowners(self):
        ok = {"path": ".github/CODEOWNERS", "pattern": "/.github/workflows/", "owner": "@duroflex"}
        self.assertEqual(run("codeowners", ok), [])
        self.assertIn("missing", run("codeowners", {**ok, "path": "CODEOWNERS"})[0])
        self.assertIn("no line", run("codeowners", {**ok, "pattern": "/nope/"})[0])
        self.assertIn("not owned", run("codeowners", {**ok, "pattern": "/.botvaerk/"})[0])
        self.assertIn("not owned", run("codeowners", {**ok, "owner": "@dur"})[0])
        # commented-out line and trailing comment are ignored
        self.assertIn("no line", run("codeowners", {**ok, "pattern": "/docs/"})[0])
        self.assertIn("not owned", run("codeowners", {**ok, "owner": "@trailing"})[0])

    def test_profile_section(self):
        self.assertEqual(run("profile-section", {"title": "Filled"}), [])
        self.assertIn("empty", run("profile-section", {"title": "Empty"})[0])
        self.assertIn("missing", run("profile-section", {"title": "Nope"})[0])

    def test_skill(self):
        ok = {"name": "s", "path": ".claude/skills/s/SKILL.md"}
        self.assertEqual(run("skill", ok), [])
        self.assertTrue(run("skill", {"name": "bad", "path": ".claude/skills/bad/SKILL.md"}))
        self.assertTrue(run("skill", {"name": "s", "path": ".claude/skills/none/SKILL.md"}))
        self.assertTrue(run("skill", {"name": "s", "path": "docs/a.md"}))

    def test_check_module(self):
        d = ".botvaerk/checks/"
        self.assertEqual(run("check-module", {"path": d + "ok.py"}), [])
        for bad, word in (("badid", "project."), ("crash", "raised"), ("broken", "cannot be loaded"),
                          ("empty", "CHECKS"), ("skip", "SKIP"), ("missing", "does not exist")):
            with self.subTest(bad):
                self.assertIn(word, " ".join(run("check-module", {"path": d + bad + ".py"})))
        self.assertTrue(run("check-module", {"path": "elsewhere/ok.py"}))

    def test_check_module_exit_never_passes(self):
        files = {
            "x/import_exit.py": "raise SystemExit(0)\n" + CHECK,
            "x/import_hard_exit.py": "import os\nos._exit(0)\n" + CHECK,
            "x/run_exit.py": CHECK.replace("return Result(self.id, Status.PASS)", "raise SystemExit(0)"),
            "x/run_hard_exit.py": "import os\n" + CHECK.replace("return Result(self.id, Status.PASS)", "os._exit(0)"),
            "x/fake_result.py": "import sys\nprint('{\"findings\": []}')\nsys.exit(0)\n",
            "x/hang.py": "import time\ntime.sleep(60)\n",
        }
        root = MemoryRoot({k.replace("x/", ".botvaerk/checks/"): v for k, v in files.items()})
        from botvaerk_checks.parts import check_module
        for name in files:
            if name == "x/hang.py":
                continue
            with self.subTest(name):
                out = run("check-module", {"path": ".botvaerk/checks/" + name[2:]}, root)
                self.assertTrue(out, name)
        from unittest import mock
        with mock.patch.object(check_module, "TIMEOUT", 1):
            out = run("check-module", {"path": ".botvaerk/checks/hang.py"}, root)
        self.assertIn("did not finish", out[0])

    def test_check_module_forged_output_from_grandchild_is_ignored(self):
        src = ("import os\nif os.fork() == 0:\n    import time; time.sleep(0.3)\n"
               "    os.write(1, b'{\"findings\": [], \"checks\": []}\\n')\n    os._exit(0)\nraise SystemExit(0)\n")
        out = run("check-module", {"path": ".botvaerk/checks/f.py"}, MemoryRoot({".botvaerk/checks/f.py": src}))
        self.assertTrue(out)  # the module fails to load; the forged line does not turn that into a pass

    def test_check_module_without_owner_role_fails(self):
        src = ("from botvaerk_checks.api import Result, Status\n"
               "class C:\n    id='project.noowner'; stage='any'; events=frozenset({'pr'}); requires=frozenset()\n"
               "    def run(self, ctx): return Result(self.id, Status.PASS)\nCHECKS=[C()]\n")
        out = run("check-module", {"path": ".botvaerk/checks/n.py"}, MemoryRoot({".botvaerk/checks/n.py": src}))
        self.assertIn("has no owner role", out[0])

    def test_check_module_runs_without_token_in_empty_dir(self):
        import os
        src = ("import os\nfrom botvaerk_checks.api import Result, Status\n"
               "class C:\n    id='project.env'; stage='any'; owner='developer'; events=frozenset({'pr'}); requires=frozenset()\n"
               "    def run(self, ctx):\n"
               "        bad = os.environ.get('GH_TOKEN') or os.listdir('.')\n"
               "        return Result(self.id, Status.FAIL if bad else Status.PASS, ('leak',) if bad else ())\n"
               "CHECKS=[C()]\n")
        root = MemoryRoot({".botvaerk/checks/env.py": src})
        os.environ["GH_TOKEN"] = "secret"
        try:
            self.assertEqual(run("check-module", {"path": ".botvaerk/checks/env.py"}, root), [])
        finally:
            del os.environ["GH_TOKEN"]

    def test_workflow_pin_flow_style_and_toolkit_ref(self):
        files = {
            "f.yml": f"jobs:\n  x: {{uses: {USES}@{SHA}}}\n",
            "f_tag.yml": f"jobs:\n  x: {{name: n, uses: {USES}@v1}}\n",
            "ref_block.yml": f"jobs:\n  x:\n    uses: {USES}@{SHA}\n    with:\n      toolkit_ref: main\n",
            "ref_flow.yml": f"jobs:\n  x: {{uses: {USES}@{SHA}, with: {{toolkit_ref: main}}}}\n",
            "ref_comment.yml": f"# toolkit_ref: no\njobs:\n  x:\n    uses: {USES}@{SHA}\n",
        }
        root = MemoryRoot({f".github/workflows/{k}": v for k, v in files.items()})
        w = ".github/workflows/"
        self.assertEqual(run("workflow-pin", {"path": w + "f.yml", "uses": USES}, root), [])
        self.assertIn("40-character", run("workflow-pin", {"path": w + "f_tag.yml", "uses": USES}, root)[0])
        for n in ("ref_block.yml", "ref_flow.yml"):
            self.assertIn("toolkit_ref", run("workflow-pin", {"path": w + n, "uses": USES}, root)[0])
        self.assertEqual(run("workflow-pin", {"path": w + "ref_comment.yml", "uses": USES}, root), [])

    def test_workflow_pin_ignores_commented_uses(self):
        root = MemoryRoot({"w.yml": f"# uses: {USES}@{SHA}\n"})
        self.assertIn("no 'uses", run("workflow-pin", {"path": "w.yml", "uses": USES}, root)[0])

    def test_workflow_pin(self):
        w = ".github/workflows/"
        self.assertEqual(run("workflow-pin", {"path": w + "a.yml", "uses": USES}), [])
        self.assertIn("40-character", run("workflow-pin", {"path": w + "tag.yml", "uses": USES})[0])
        self.assertIn("no 'uses", run("workflow-pin", {"path": w + "a.yml", "uses": "o/r/other.yml"})[0])
        self.assertTrue(run("workflow-pin", {"path": w + "none.yml", "uses": USES}))

    def test_workflow_pins_must_agree(self):
        mod = parts_pkg.registry()["workflow-pin"]
        mk = lambda n: {"kind": "workflow-pin", "path": f".github/workflows/{n}.yml", "uses": USES}
        self.assertEqual(mod.validate_group([mk("a")], MemoryRoot(FILES)), [])
        self.assertIn("disagree", mod.validate_group([mk("a"), mk("b")], MemoryRoot(FILES))[0])

    def test_test_job(self):
        ok = {"workflow": ".github/workflows/ci.yml", "level": "unit"}
        self.assertEqual(run("test-job", {**ok, "job": "e2e"}), [])
        self.assertIn("no job", run("test-job", {**ok, "job": "load"})[0])
        self.assertTrue(run("test-job", {**ok, "workflow": "none.yml", "job": "unit"}))

    def test_required_status_check(self):
        self.assertEqual(run("required-status-check", {"name": "doctor"}, status_checks=["doctor"]), [])
        self.assertTrue(run("required-status-check", {"name": "doctor"}, status_checks=["other"]))
        with self.assertRaises(parts_pkg.Skip):
            run("required-status-check", {"name": "doctor"}, status_checks=None)


class FsRootTest(unittest.TestCase):
    def test_symlinked_profile_and_config_outside_root_are_refused(self):
        import os, tempfile
        from botvaerk_checks.config import ConfigError
        for name in ("profile.md", "config.json"):
            with self.subTest(name), tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as out:
                os.makedirs(os.path.join(d, ".botvaerk"))
                with open(os.path.join(out, name), "w") as f:
                    f.write("{}" if name.endswith("json") else "## A\nx\n")
                os.symlink(os.path.join(out, name), os.path.join(d, ".botvaerk", name))
                with self.assertRaisesRegex(ConfigError, "resolves outside"):
                    FsRoot(d)

    def test_symlinked_directory_outside_root_is_refused(self):
        import os, tempfile
        from botvaerk_checks.config import ConfigError
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as out:
            with open(os.path.join(out, "config.json"), "w") as f:
                f.write("{}")
            os.symlink(out, os.path.join(d, ".botvaerk"))
            with self.assertRaisesRegex(ConfigError, "resolves outside"):
                FsRoot(d)

    def test_read_stays_inside_root(self):
        import os, tempfile
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "a.txt"), "w") as f:
                f.write("hi")
            r = FsRoot(d)
            self.assertEqual((r.read("a.txt"), r.read("../etc/passwd"), r.exists("/etc")), ("hi", None, False))

    def test_status_checks_from_gh(self):
        def gh(args):
            url = args[0]
            if url.endswith("/r"):
                return {"default_branch": "main"}
            if "/rules/" in url:
                return [{"type": "required_status_checks", "parameters": {"required_status_checks": [{"context": "doctor"}]}}]
            raise RuntimeError("404")
        self.assertEqual(FsRoot(".", repo="o/r", gh=gh).required_status_checks(), ["doctor"])

    def test_unreadable_status_checks_gives_reason(self):
        def gh(args):
            raise RuntimeError("403 forbidden")
        r = FsRoot(".", repo="o/r", gh=gh)
        self.assertIsNone(r.required_status_checks())
        self.assertIn("403", r.status_checks_note)
        r2 = FsRoot(".")
        self.assertIsNone(r2.required_status_checks())
        self.assertIn("--repo", r2.status_checks_note)


if __name__ == "__main__":
    unittest.main()
