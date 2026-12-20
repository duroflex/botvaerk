import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_codeowners_complete import CodeownersComplete
from botvaerk_checks.context.fixture import FixtureContext

OWNERS = "/docs/ @own\n/src/ @own\n/src/gen/\n"


def run(changed, files=None, **extra):
    return CodeownersComplete().run(FixtureContext({"changed_files": changed, "files": files if files is not None else {".github/CODEOWNERS": OWNERS}, **extra}))


class CodeownersCompleteTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run(["docs/a.md", "src/x/y.py"]).status, Status.PASS)

    def test_fail_names_unowned(self):
        r = run(["docs/a.md", "tools/t.py", "other.txt"])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("other.txt, tools/t.py", r.findings[0])
        self.assertNotIn("docs/a.md", r.findings[0])

    def test_rule_without_owner_is_unowned(self):
        self.assertEqual(run(["src/gen/a.py"]).status, Status.FAIL)

    def test_last_match_wins(self):
        files = {"CODEOWNERS": "* @a\n/docs/\n"}
        self.assertEqual(run(["docs/a.md"], files).status, Status.FAIL)
        self.assertEqual(run(["x.md"], files).status, Status.PASS)

    def test_no_codeowners_fails(self):
        r = run(["a"], {})
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("no CODEOWNERS", r.findings[0])

    def test_lookup_order(self):
        files = {".github/CODEOWNERS": "/a @x\n", "CODEOWNERS": "* @y\n"}
        self.assertEqual(run(["b"], files).status, Status.FAIL)
        self.assertEqual(run(["b"], {"docs/CODEOWNERS": "* @y\n"}).status, Status.PASS)

    def test_deleted_files_and_old_names_ignored(self):
        ch = [{"filename": "docs/a.md"}, {"filename": "zz", "status": "removed"},
              {"filename": "docs/n.md", "status": "renamed", "previous_filename": "old.md"}]
        self.assertEqual(run(["docs/a.md", "zz", "docs/n.md", "old.md"], pr_file_changes=ch).status, Status.PASS)

    def test_many_unowned_are_truncated(self):
        r = run([f"u{i:02}.txt" for i in range(25)])
        self.assertIn("and 5 more", r.findings[0])

    def test_pr_event_only(self):
        self.assertEqual(CodeownersComplete.events, frozenset({"pr"}))

    def test_skip_no_files(self):
        self.assertEqual(run([]).status, Status.SKIP)
