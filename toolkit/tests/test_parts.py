import unittest

from botvaerk_checks import parts as parts_pkg
from botvaerk_checks.root import FsRoot, MemoryRoot

SHA = "a" * 40
SHA2 = "b" * 40
CHECK = '''
from botvaerk_checks.api import Result, Status
class C:
    id = "project.ok"; stage = "any"; events = frozenset({"pr"}); requires = frozenset()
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
    ".github/workflows/ci.yml": "jobs:\n  unit:\n    runs-on: x\n  e2e:\n    runs-on: x\n",
}
USES = "o/r/.github/workflows/w.yml"


def run(kind, part, root=None, **kw):
    mod = parts_pkg.registry()[kind]
    return mod.validate({"kind": kind, **part}, root or MemoryRoot(FILES, **kw))


class PartsTest(unittest.TestCase):
    def test_registry_discovers_all_kinds(self):
        self.assertEqual(set(parts_pkg.registry()), {"file", "profile-section", "skill", "check-module",
                                                     "workflow-pin", "test-job", "required-status-check"})

    def test_file(self):
        self.assertEqual(run("file", {"path": "docs/a.md"}), [])
        self.assertEqual(run("file", {"path": "docs"}), [])
        self.assertTrue(run("file", {"path": "docs/nope.md"}))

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
