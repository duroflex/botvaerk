import json
import os
import tempfile
import unittest

from botvaerk_checks import runner
from botvaerk_checks.config import Config, Profile
from botvaerk_checks.context.fixture import FixtureContext
from botvaerk_checks.context.github import GhNotFound, GitHubContext
from botvaerk_checks.root import FsRoot, MemoryRoot, SplitRoot

from .helpers import cli3, fixture_file, pr
from .test_context_github import R, fake


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


class TrustedViewTest(unittest.TestCase):
    def setUp(self):
        self.d = os.path.realpath(tempfile.mkdtemp())
        write(os.path.join(self.d, ".botvaerk/rules.json"), "{}")
        write(os.path.join(self.d, ".github/workflows/a.yml"), "x")
        write(os.path.join(self.d, ".github/workflows/sub/b.yml"), "x")
        os.symlink("/etc/hostname", os.path.join(self.d, "leak"))
        self.view = runner.TrustedView(FixtureContext({"files": {"head-only": "h"}}), Config(), Profile(), trusted_dir=self.d, checks=[type("C", (), {"id": "x.y"})()])

    def test_reads_only_the_trusted_dir(self):
        self.assertEqual(self.view.trusted_read(".botvaerk/rules.json"), "{}")
        self.assertIsNone(self.view.trusted_read("head-only"))
        self.assertIsNone(self.view.trusted_read("missing"))
        self.assertIsNone(self.view.trusted_read("../etc/passwd"))
        self.assertIsNone(self.view.trusted_read("leak"))  # symlink out of the root
        self.assertEqual(self.view.read("head-only"), "h")  # head data still delegated

    def test_unreadable_binary_is_none(self):
        with open(os.path.join(self.d, "bin"), "wb") as f:
            f.write(b"\xff\xfe\x00")
        self.assertIsNone(self.view.trusted_read("bin"))

    def test_list(self):
        self.assertEqual(self.view.trusted_list(".github/workflows/"), [".github/workflows/a.yml", ".github/workflows/sub/b.yml"])
        self.assertEqual(self.view.trusted_list("nope/"), [])
        self.assertEqual(self.view.trusted_list("../"), [])

    def test_no_trusted_dir_reads_nothing(self):
        v = runner.TrustedView(FixtureContext(), Config(), Profile())
        self.assertEqual((v.trusted_read("a"), v.trusted_list("a"), v.trusted_checks), (None, [], {}))

    def test_registry_by_id(self):
        self.assertEqual(list(self.view.trusted_checks), ["x.y"])


class ContextDefaultsTest(unittest.TestCase):
    def test_github_head_sha_and_run_info(self):
        gh = GitHubContext(R, 5, gh=fake({f"repos/o/r/actions/runs/7": {"id": 7}}))
        self.assertEqual(gh.head_sha, "abc")
        self.assertTrue(gh.can_verify_runs)
        self.assertEqual(gh.run_info("o", "r", "7"), {"id": 7})

    def test_github_run_not_found_is_none(self):
        def gone(path):
            raise GhNotFound("404")
        self.assertIsNone(GitHubContext(R, 5, gh=gone).run_info("o", "r", 1))

    def test_github_and_local_have_no_trusted_view_by_default(self):
        from tests.test_context_local import make_local
        for c in (GitHubContext(R, 5, gh=fake()), make_local()):
            self.assertEqual((c.trusted_read("a"), c.trusted_list("a"), c.trusted_checks, list(c.checkout_roots)), (None, [], None, []))
        self.assertFalse(make_local().can_verify_runs)
        self.assertIsNone(make_local().run_info("o", "r", 1))

    def test_local_head_sha(self):
        from tests.test_context_local import make_local
        self.assertRegex(make_local().head_sha, r"^[0-9a-f]{40}$")

    def test_fixture_trusted_view_defaults_to_files_and_can_differ(self):
        same = FixtureContext({"files": {"a": "1", "b/c": "2"}})
        self.assertEqual((same.trusted_read("a"), same.trusted_list("b/")), ("1", ["b/c"]))
        apart = FixtureContext({"files": {"a": "1"}, "trusted_files": {"a": "0"}})
        self.assertEqual((apart.read("a"), apart.trusted_read("a")), ("1", "0"))

    def test_fixture_runs(self):
        off = FixtureContext()
        self.assertFalse(off.can_verify_runs)
        on = FixtureContext({"runs": {"7": {"id": 7}}})
        self.assertTrue(on.can_verify_runs)
        self.assertEqual((on.run_info("o", "r", 7), on.run_info("o", "r", 8), off.run_info("o", "r", 7)), ({"id": 7}, None, None))


class ListCodeTest(unittest.TestCase):
    def test_memory_root(self):
        r = MemoryRoot({".github/workflows/a.yml": "x", "b": "y"})
        self.assertEqual(r.list_code(".github/workflows/"), [".github/workflows/a.yml"])

    def test_fs_root_stays_inside(self):
        d = os.path.realpath(tempfile.mkdtemp())
        write(os.path.join(d, ".github/workflows/a.yml"), "x")
        r = FsRoot(d)
        self.assertEqual(r.list_code(".github/workflows/"), [".github/workflows/a.yml"])
        self.assertEqual(r.list_code("../"), [])
        self.assertEqual(r.list_code("nope/"), [])

    def test_split_root_lists_trusted_side(self):
        s = SplitRoot(MemoryRoot({".github/workflows/t.yml": "x"}), MemoryRoot({".github/workflows/h.yml": "x"}))
        self.assertEqual(s.list_code(".github/workflows/"), [".github/workflows/t.yml"])

    def test_base_root_is_abstract(self):
        from botvaerk_checks.root import Root
        with self.assertRaises(NotImplementedError):
            Root().list_code("x")


class CliBaseRulesTest(unittest.TestCase):
    """End to end: --trusted-root supplies rules.json, workflows and the check registry; the head cannot override them."""

    def setUp(self):
        d = os.path.realpath(tempfile.mkdtemp())
        self.trusted = os.path.join(d, "trusted")
        rules = {"rules": [{"id": "r1", "role": "qa", "decision": "https://github.com/o/r/issues/5", "enforced_by": {"check": "build.pr-size"},
                            "evidence_run": "https://github.com/o/r/actions/runs/1", "run_posted_at": "https://github.com/o/r/issues/5", "last_run": "2020-01-01"}]}
        write(os.path.join(self.trusted, ".botvaerk/rules.json"), json.dumps(rules))
        write(os.path.join(self.trusted, ".github/workflows/w.yml"), "on: pull_request\njobs:\n  a:\n    steps:\n      - run: python3 -P -m botvaerk_checks run --event pr --only build.pr-size --context github --trusted-root /tmp/base\n")
        write(os.path.join(self.trusted, ".botvaerk/config.json"), "{}")
        self.fx = fixture_file(d, pr("claude/feat-1-x", "body"))

    def test_base_rules_judge_the_pr(self):
        rc, out, err = cli3("run", "--event", "pr", "--fixture", self.fx, "--trusted-root", self.trusted, "--only", "any.rules-alive", "--format", "json")
        self.assertEqual(rc, 1, err)
        text = json.dumps(json.loads(out))
        self.assertIn("last ran", text)
        self.assertNotIn("no workflow runs it", text)  # wired through the event invocation
