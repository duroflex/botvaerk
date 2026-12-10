import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_no_file_overlap import NoFileOverlap
from botvaerk_checks.context.fixture import FixtureContext


def run(mine, others, config=None):
    return NoFileOverlap().run(FixtureContext({"changed_files": mine, "open_pr_files": others, "config": config}))


class NoFileOverlapTest(unittest.TestCase):
    def test_pass_when_no_shared_file(self):
        self.assertEqual(run(["a.py"], {"7": ["b.py"]}).status, Status.PASS)

    def test_warn_names_the_other_pr_and_file(self):
        r = run(["a.py", "b.py"], {"7": ["b.py"], "9": ["z"]})
        self.assertEqual(r.status, Status.WARN)
        self.assertEqual(len(r.findings), 1)
        self.assertIn("#7", r.findings[0])
        self.assertIn("b.py", r.findings[0])

    def test_changelog_fragments_are_ignored_by_default(self):
        self.assertEqual(run(["changelog.d/1-x.md"], {"7": ["changelog.d/1-x.md"]}).status, Status.PASS)

    def test_ignore_globs_param(self):
        cfg = {"params": {"build.no-file-overlap": {"ignore_globs": ["docs/*"]}}}
        self.assertEqual(run(["docs/a.md"], {"7": ["docs/a.md"]}, cfg).status, Status.PASS)
        self.assertEqual(run(["changelog.d/a.md"], {"7": ["changelog.d/a.md"]}, cfg).status, Status.WARN)

    def test_skip_without_other_prs(self):
        self.assertEqual(run(["a"], {}).status, Status.SKIP)


if __name__ == "__main__":
    unittest.main()
