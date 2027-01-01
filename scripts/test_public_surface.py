"""Tests for public_surface.py and the version assemble_changelog.py picks from it (#545)."""
import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest

import assemble_changelog
import public_surface as surface

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

PROJECT = {
    ".github/workflows/reusable-x.yml": """on:
  workflow_call:
    inputs:
      base:
        type: string
        required: false
        default: main
    secrets:
      key:
        required: false
    outputs:
      sha:
        value: x
permissions: {}
jobs:
  go:
    name: go job
    permissions:
      contents: read
    steps:
      - run: echo
""",
    "examples/a/caller.yml": "jobs:\n  a:\n    uses: o/botvaerk/.github/workflows/reusable-x.yml@sha\n",
    "toolkit/botvaerk_checks/checks/build_a.py": """DEFAULT = 3


class A:
    id = "build.a"
    events = frozenset({"pr", "local"})

    def run(self, ctx):
        params = ctx.config.params(self.id)
        number("x", params, "limit", DEFAULT)
        for key in ("one", "two"):
            params.get(key)
        return ctx.config.params(self.id).get("words"), params["glob"]
""",
    "toolkit/botvaerk_checks/config.py": 'KEY = "paths"\nKEYS = {"owner", KEY}\n',
    "toolkit/botvaerk_tool/__main__.py": """import argparse

from . import more

CHOICES = ("a", "b")


def main(argv=None):
    p = argparse.ArgumentParser(prog="botvaerk_tool")
    sub = p.add_subparsers(dest="cmd")
    for name in ("one", "two"):
        s = sub.add_parser(name)
        s.add_argument("--n", type=int, default=5)
        if name == "two":
            s.add_argument("--mode", choices=CHOICES, required=True)
    more.add(sub.add_parser("three"))
    return p.parse_args(argv)
""",
    "toolkit/botvaerk_tool/more.py": "def add(parser):\n    g = parser.add_mutually_exclusive_group()\n    g.add_argument('path')\n",
    "plugins/botvaerk-guard/hooks/git_guard.py": 'DEFAULTS = {"branch_prefix": "claude/"}\n',
    "docs/use.md": "Run `python3 scripts/tool.py`. Tests: scripts/test_tool.py.\n",
    "docs/adr/1.md": "the agent runs scripts/private.py\n",
    "scripts/tool.py": "import argparse\nap = argparse.ArgumentParser(prog='t')\nap.add_argument('--dry-run', action='store_true')\n",
    "scripts/test_tool.py": "import unittest\n",
    "scripts/private.py": "",
    ".botvaerk/labels.json": '[{"name": "stage:", "prefix": true}]',
    "plugins/p/skills/s/SKILL.md": "x",
    "plugins/p/commands/setup.md": "x",
}


def write(root, files):
    for rel, text in files.items():
        os.makedirs(os.path.dirname(os.path.join(root, rel)), exist_ok=True)
        with open(os.path.join(root, rel), "w", encoding="utf-8") as f:
            f.write(text)


def read(root, rel):
    with open(os.path.join(root, rel), encoding="utf-8") as f:
        return f.read()


def run(module, *args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = module.main(list(args))   # assemble_changelog takes the program name first
    return code, out.getvalue()


class Repo(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        write(self.root, PROJECT)
        self.git("init", "-q")

    def git(self, *args):
        subprocess.run(["git", "-C", self.root, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "x", "--allow-empty")

    def change(self, rel, old, new):
        text = read(self.root, rel)
        self.assertIn(old, text)
        write(self.root, {rel: text.replace(old, new)})


class Collect(Repo):
    def test_everything_a_project_relies_on(self):
        found = surface.collect(surface.Tree(self.root))
        w = "workflow reusable-x.yml"
        self.assertEqual(found[f"{w} input base"], {"default": "main", "required": False, "type": "string"})
        self.assertEqual(found[f"{w} job go"], {"name": "go job"})
        for key in (w, f"{w} secret key", f"{w} output sha", f"{w} permission contents", "config owner", "config paths",
                    "skill p:s", "plugin command p:setup", "command botvaerk_tool one"):
            self.assertIn(key, found)
        self.assertEqual(found["example examples/a/caller.yml"], {"calls": ["reusable-x.yml"]})
        self.assertEqual(found["check build.a"], {"events": ["local", "pr"]})
        self.assertEqual({k.split()[-1] for k in found if k.startswith("check build.a param")},
                         {"limit", "one", "two", "words", "glob"})
        self.assertEqual(found["command botvaerk_tool one option --n"], {"default": 5, "required": False})
        self.assertEqual(found["command botvaerk_tool two option --mode"], {"choices": ["a", "b"], "required": True})
        self.assertNotIn("command botvaerk_tool one option --mode", found)
        self.assertEqual(found["command botvaerk_tool three option path"], {"required": True})
        self.assertEqual(found["guard config branch_prefix"], {"default": "claude/"})
        self.assertEqual(found["label stage:"], {"prefix": True})
        self.assertEqual(found["command scripts/tool.py option --dry-run"], {"action": "store_true", "required": False})
        self.assertEqual([k for k in found if k.startswith("command scripts/") and " option " not in k],
                         ["command scripts/tool.py"])

    def test_a_commit_reads_like_a_folder(self):
        self.commit()
        self.assertEqual(surface.collect(surface.Tree(self.root, "HEAD")), surface.collect(surface.Tree(self.root)))

    def test_the_repository_file_is_current(self):
        self.assertEqual(run(surface, "--root", ROOT)[0], 0)


class Compare(unittest.TestCase):
    W = "workflow a.yml"

    def check(self, old, new, broken=(), added=()):
        got = surface.compare({self.W: {}, **old}, {self.W: {}, **new})
        self.assertEqual((len(got[0]), len(got[1])), (len(broken), len(added)), got)
        for lines, words in zip(got, (broken, added)):
            for word in words:
                self.assertIn(word, "\n".join(lines))

    def test_breaking_and_not(self):
        key = f"{self.W} input x"
        optional = {"required": False, "default": "1"}
        self.check({key: optional}, {}, broken=["removed or renamed"])
        self.check({}, {key: optional}, added=[key])
        self.check({}, {key: {"required": True}}, broken=["new and required"])
        self.check({key: optional}, {key: {"required": True, "default": "1"}}, broken=["required changed"])
        self.check({key: {"required": True}}, {key: {"required": False, "default": ""}})
        self.check({key: optional}, {key: {"required": False, "default": "2"}}, broken=["default changed"])
        grant, read_, write_ = f"{self.W} permission issues", {"level": "read"}, {"level": "write"}
        self.check({}, {grant: read_}, broken=["callers must now grant"])
        self.check({grant: read_}, {})
        self.check({grant: write_}, {grant: read_})
        self.check({grant: read_}, {grant: write_}, broken=["level changed"])
        self.check({"check a": {"events": ["pr", "local"]}}, {"check a": {"events": ["local", "weekly"]}},
                   broken=["events lost pr"], added=["events weekly"])

    def test_a_removed_workflow_is_one_line(self):
        self.assertEqual(surface.compare({self.W: {}, f"{self.W} input x": {}}, {})[0], [f"removed or renamed: {self.W}"])


class BreakingMarker(unittest.TestCase):
    def test_only_at_the_start_of_a_bullet_outside_comments(self):
        for text in ("- **Breaking**: x", "**Breaking** (#1): x", "- a\n- **Breaking** for y"):
            self.assertTrue(surface.breaking_lines(text), text)
        for text in ("This is not **Breaking**", "- not **Breaking**", "<!-- **Breaking** -->", "<!--\n- **Breaking**\n-->\n- a",
                     "- a\n  **Breaking** in passing", "- a <!-- open\n- **Breaking**"):
            self.assertFalse(surface.breaking_lines(text), text)


class Gate(Repo):
    def setUp(self):
        super().setUp()
        self.commit()
        self.assertEqual(run(surface, "--write", "--root", self.root)[0], 0)
        self.commit()
        self.git("branch", "base")

    def gate(self, ref="base"):
        return run(surface, "--against", ref, "--root", self.root)

    def test_out_of_date_names_the_difference_and_the_command(self):
        self.change("plugins/botvaerk-guard/hooks/git_guard.py", "claude/", "bot/")
        code, out = run(surface, "--root", self.root)
        self.assertEqual(code, 1)
        for text in ("guard config branch_prefix: default changed", "public_surface.py --write"):
            self.assertIn(text, out)

    def test_a_break_needs_a_new_breaking_fragment(self):
        self.change(".github/workflows/reusable-x.yml", "      base:", "      trunk:")
        run(surface, "--write", "--root", self.root)
        self.commit()
        code, out = self.gate()
        self.assertEqual(code, 1)
        self.assertIn("removed or renamed: workflow reusable-x.yml input base", out)
        self.assertIn("starts with **Breaking**", out)
        write(self.root, {"changelog.d/1-x.md": "- **Breaking**: `base` is `trunk`.\n"})
        self.commit()
        self.assertEqual(self.gate()[0], 0)
        self.git("branch", "-f", "base")   # an old fragment does not speak for the next change
        self.change(".github/workflows/reusable-x.yml", "      trunk:", "      main:")
        run(surface, "--write", "--root", self.root)
        self.assertEqual(self.gate()[0], 1)

    def test_a_base_without_the_file_passes_and_an_unknown_ref_fails(self):
        self.git("rm", "-q", "--cached", surface.FILE)
        self.git("commit", "-qm", "gone")
        self.git("branch", "-f", "base")
        code, out = self.gate()
        self.assertEqual(code, 0, out)
        self.assertIn("nothing to compare", out)
        self.assertEqual(self.gate("no-such-ref")[0], 1)


class PickedVersion(Repo):
    def setUp(self):
        super().setUp()
        write(self.root, {"CHANGELOG.md": "# C\n\n## 1.2.3\n- x\n", "changelog.d/README.md": "rule\n"})
        self.commit()

    def release(self, *args, fragment="- a fix\n"):
        write(self.root, {"changelog.d/1-a.md": fragment})
        paths = [os.path.join(self.root, "changelog.d"), os.path.join(self.root, "CHANGELOG.md")]
        version = [a for a in args[:1] if not a.startswith("-")]
        before = read(self.root, "CHANGELOG.md")
        code, out = run(assemble_changelog, "assemble_changelog.py", *version, *paths, *args[len(version):])
        after = read(self.root, "CHANGELOG.md")
        write(self.root, {"CHANGELOG.md": before})
        return (after.split("## ")[1].split()[0] if code == 0 else None), out

    def test_from_the_surface_and_the_fragments(self):
        self.assertEqual(self.release()[0], "1.2.4")
        self.assertEqual(self.release(fragment="- **Breaking**: x\n")[0], "2.0.0")
        write(self.root, {"plugins/p/skills/new/SKILL.md": "x"})
        self.assertEqual(self.release()[0], "1.3.0")
        os.remove(os.path.join(self.root, "plugins/p/skills/s/SKILL.md"))
        version, out = self.release()
        self.assertEqual(version, "2.0.0")
        self.assertIn("broken since the last release: removed or renamed: skill p:s", out)

    def test_lower_than_computed_needs_force(self):
        self.assertIn("pass --force", self.release("1.2.4", fragment="- **Breaking**: x\n")[1])
        self.assertIn("pass --force", self.release("--bump", "patch", fragment="- **Breaking**: x\n")[1])
        self.assertEqual(self.release("1.2.4", "--force", fragment="- **Breaking**: x\n")[0], "1.2.4")
        self.assertEqual(self.release("--bump", "major")[0], "2.0.0")

    def test_before_one_the_places_shift_and_one_is_asked_for(self):
        self.assertEqual([assemble_changelog.next_version("0.15.0", x) for x in ("major", "minor", "patch")],
                         ["0.16.0", "0.15.1", "0.15.1"])
        write(self.root, {"CHANGELOG.md": "# C\n\n## 0.15.0\n- x\n"})
        self.commit()
        self.assertEqual(self.release("1.0.0")[0], "1.0.0")

    def test_without_a_last_release_ask(self):
        write(self.root, {"CHANGELOG.md": "# C\n\n## 9.0.0\n- not committed\n"})
        self.assertIn("give a version or --bump", self.release()[1])
        self.assertEqual(self.release("--bump", "patch")[0], "9.0.1")
        self.assertEqual(self.release("--since", "HEAD")[0], "9.0.1")


if __name__ == "__main__":
    unittest.main()
