import os
import subprocess
import tempfile
import unittest
from unittest import mock

from botvaerk_checks import runner
from botvaerk_checks.context import load, local
from botvaerk_checks.context.local import LocalContext
from tests.helpers import cli3


def git(d, *a):
    subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@e", *a], cwd=d, check=True, capture_output=True)


def write(d, name, text):
    p = os.path.join(d, name)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(text)


def make_repo():
    d = tempfile.mkdtemp()
    git(d, "init", "-q", "-b", "main")
    write(d, "base.txt", "x\n")
    git(d, "add", "."); git(d, "commit", "-qm", "base")
    git(d, "checkout", "-qb", "claude/feat-3-y")
    write(d, "new.txt", "a\nb\n")
    write(d, ".botvaerk/config.json", '{"owner": "me"}')
    write(d, ".botvaerk/profile.md", "# P\n- one\n")
    git(d, "add", "."); git(d, "commit", "-qm", "Add things")
    return d


def make_local():
    return LocalContext(base="main", cwd=make_repo())


class LocalContextTest(unittest.TestCase):
    def test_facets(self):
        d = make_repo()
        write(d, "body.md", "Closes #3")
        c = LocalContext(base="main", body_file=os.path.join(d, "body.md"), cwd=d)
        self.assertEqual(c.pr["head_ref"], "claude/feat-3-y")
        self.assertEqual(c.pr["title"], "Add things")
        self.assertEqual(c.pr["body"], "Closes #3")
        self.assertEqual(c.pr["base_ref"], "main")
        self.assertEqual(sorted(c.changed_files), [".botvaerk/config.json", ".botvaerk/profile.md", "new.txt"])
        self.assertEqual(c.diff_stat["files"], 3)
        self.assertEqual(c.read("new.txt"), "a\nb\n")
        self.assertIsNone(c.read("missing"))
        self.assertEqual(c.config.owner, "me")
        self.assertEqual(c.profile.bullets("P"), ["one"])
        self.assertEqual((c.label_events, c.comments, c.issue), ([], [], None))

    def test_file_names_are_read_exactly(self):
        d = make_repo()
        names = ["web/bop\u00e6l.txt", "with space.txt", "with\ttab.txt", 'with"quote.txt']
        for name in names:
            write(d, name, "a\n")
        git(d, "add", "."); git(d, "commit", "-qm", "names")
        c = LocalContext(base="main", cwd=d)
        for name in names:
            self.assertIn(name, c.changed_files)
            self.assertIn(name, c.tree)
            self.assertEqual(c.diff_stat["per_file"][name], {"additions": 1, "deletions": 0})
            self.assertEqual(c.read(name), "a\n")

    def test_commits_not_on_base_with_author_dates(self):
        d = make_repo()
        c = LocalContext(base="main", cwd=d)
        self.assertEqual(len(c.commits), 1)
        self.assertRegex(c.commits[0]["author_date"], r"^\d{4}-\d\d-\d\dT")
        self.assertEqual(LocalContext(base="main", cwd=d).commits[0]["sha"], c.head_sha)

    def test_tree_lists_tracked_files_sorted(self):
        d = make_repo()
        write(d, "untracked.md", "x")
        c = LocalContext(base="main", cwd=d)
        self.assertEqual(c.tree, [".botvaerk/config.json", ".botvaerk/profile.md", "base.txt", "new.txt"])
        self.assertIs(c.tree, c.tree)

    def test_default_body_empty_and_load(self):
        d = make_repo()
        self.assertEqual(LocalContext(base="main", cwd=d).pr["body"], "")
        self.assertIsInstance(load("local", base="main"), LocalContext)

    def test_missing_body_file_is_usage_error(self):
        rc, _, _ = cli3("run", "--event", "local", "--context", "local", "--body-file", "/nonexistent/x")
        self.assertEqual(rc, 2)

    def test_run_builds_trusted_root_from_merge_base(self):
        d = tempfile.mkdtemp()
        git(d, "init", "-q", "-b", "main")
        write(d, ".botvaerk/config.json", '{"owner": "boss"}')
        git(d, "add", "."); git(d, "commit", "-qm", "rules")
        git(d, "checkout", "-qb", "claude/feat-3-y")
        write(d, ".botvaerk/config.json", '{"owner": "boss", "waivers": {"build.pr-closes": "sneaky"}}')
        seen = {}

        class Probe:
            id = "any.probe"; owner = "qa"; stage = "any"; events = frozenset({"local"}); requires = frozenset()

            def run(self, ctx):
                from botvaerk_checks.api import Result, Status
                seen["owner"] = ctx.config.owner
                seen["waiver"] = ctx.config.waiver("build.pr-closes")
                return Result(self.id, Status.PASS, (), "")
        old = os.getcwd()
        os.chdir(d)
        try:
            with mock.patch.object(runner, "discover", return_value=[Probe()]):
                rc, _, err = cli3("run", "--event", "local", "--context", "local", "--base", "main")
        finally:
            os.chdir(old)
        self.assertEqual(rc, 0, err)
        self.assertEqual(seen["owner"], "boss")
        self.assertFalse(seen["waiver"])

    def test_area_claim_judges_a_non_ascii_file_name(self):
        d = tempfile.mkdtemp()
        git(d, "init", "-q", "-b", "main")
        write(d, "CODEOWNERS", "# area: api\n/api/ @o\n# area: web\n/web/ @o\n")
        git(d, "add", "."); git(d, "commit", "-qm", "base")
        git(d, "checkout", "-qb", "claude/feat-3-y")
        write(d, "web/bop\u00e6l.txt", "a\n")
        git(d, "add", "."); git(d, "commit", "-qm", "head")
        old = os.getcwd()
        os.chdir(d)
        try:
            self.assertEqual(cli3("areas", "claim", "api")[0], 0)
            rc, out, err = cli3("run", "--event", "local", "--context", "local", "--base", "main",
                                "--only", "build.area-claim")
        finally:
            os.chdir(old)
        self.assertEqual(rc, 1, err)
        self.assertIn("web/bop\u00e6l.txt -> web", out)

    def test_export_trusted_root_empty_when_absent_and_cleanup(self):
        d = make_repo()
        git(d, "checkout", "-q", "main")
        with local.trusted_root_from_merge_base("main", cwd=d) as root:
            self.assertEqual(os.listdir(root), [])
        self.assertFalse(os.path.exists(root))

    def test_trusted_root_holds_base_workflows_not_head_ones(self):
        d = tempfile.mkdtemp()
        git(d, "init", "-q", "-b", "main")
        write(d, ".github/workflows/ci.yml", "base: 1\n")
        git(d, "add", "."); git(d, "commit", "-qm", "base")
        git(d, "checkout", "-qb", "claude/feat-3-y")
        write(d, ".github/workflows/ci.yml", "head: 1\n")
        write(d, ".github/workflows/new.yml", "new\n")
        git(d, "add", "."); git(d, "commit", "-qm", "head")
        with local.trusted_root_from_merge_base("main", cwd=d) as root:
            self.assertEqual(sorted(os.listdir(os.path.join(root, ".github/workflows"))), ["ci.yml"])
            self.assertEqual(open(os.path.join(root, ".github/workflows/ci.yml")).read(), "base: 1\n")

    def test_trusted_root_holds_base_codeowners_from_every_location(self):
        for path in (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS"):
            d = tempfile.mkdtemp()
            git(d, "init", "-q", "-b", "main")
            write(d, path, "# area: base\n* @o\n")
            git(d, "add", "."); git(d, "commit", "-qm", "base")
            git(d, "checkout", "-qb", "claude/feat-3-y")
            write(d, path, "# area: head\n* @o\n")
            git(d, "add", "."); git(d, "commit", "-qm", "head")
            with local.trusted_root_from_merge_base("main", cwd=d) as root:
                with open(os.path.join(root, path)) as f:
                    self.assertEqual(f.read(), "# area: base\n* @o\n")

    def test_linguist_generated_does_not_apply_without_it_in_the_trusted_root(self):
        d = tempfile.mkdtemp()
        git(d, "init", "-q", "-b", "main")
        write(d, ".gitattributes", "gen.txt linguist-generated\n")
        git(d, "add", "."); git(d, "commit", "-qm", "base")
        with local.trusted_root_from_merge_base("main", cwd=d) as root:
            self.assertFalse(os.path.exists(os.path.join(root, ".gitattributes")))


if __name__ == "__main__":
    unittest.main()
