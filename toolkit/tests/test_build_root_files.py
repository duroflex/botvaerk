"""`build.root-files`: nothing unexpected at the repo root."""
import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks import build_root_files as rf
from botvaerk_checks.context.fixture import FixtureContext

ALLOW = '{"allow": ["README.md", "src", ".botvaerk"]}'


def run(changed, tree=None, config=ALLOW, head_config=None):
    head = {} if head_config is None else {rf.PATH: head_config}
    return rf.RootFiles().run(FixtureContext({
        "changed_files": changed, "tree": changed if tree is None else tree,
        "files": head, "trusted_files": {} if config is None else {rf.PATH: config}}))


class RootFiles(unittest.TestCase):
    def test_listed_entries_pass(self):
        self.assertEqual(run(["README.md", "src/a/b.py"]).status, Status.PASS)

    def test_unlisted_file_and_directory_fail(self):
        result = run(["notes.txt", "tmp/x", "src/a"])
        self.assertEqual(result.status, Status.FAIL)
        self.assertEqual(len(result.findings), 2)
        self.assertIn("'notes.txt'", result.findings[0])
        self.assertIn("'tmp'", result.findings[1])

    def test_deleting_an_unlisted_entry_passes(self):
        self.assertEqual(run(["notes.txt"], tree=["README.md"]).status, Status.PASS)

    def test_untouched_unlisted_entry_passes(self):
        self.assertEqual(run(["src/a"], tree=["src/a", "old.txt"]).status, Status.PASS)

    def test_skip_when_not_configured(self):
        self.assertEqual(run(["notes.txt"], config=None).status, Status.SKIP)

    def test_change_cannot_widen_its_own_list(self):
        result = run(["notes.txt"], head_config='{"allow": ["notes.txt"]}')
        self.assertEqual(result.status, Status.FAIL)

    def test_bad_config_fails(self):
        for text in ("{", "[]", "{}", '{"allow": "a"}', '{"allow": ["a/b"]}', '{"allow": [], "alow": []}',
                     '{"allow": [], "block_blanket_staging": "yes"}'):
            with self.subTest(text):
                self.assertEqual(run(["README.md"], config=text).status, Status.FAIL)


if __name__ == "__main__":
    unittest.main()
