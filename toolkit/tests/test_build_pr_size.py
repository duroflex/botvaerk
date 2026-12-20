import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_pr_size import PrSize
from botvaerk_checks.context.fixture import FixtureContext


def run(pr, diff_stat=None, config=None):
    return PrSize().run(FixtureContext({"pr": pr, "diff_stat": diff_stat or {}, "config": config}))


class PrSizeTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(run({"additions": 200, "deletions": 199}).status, Status.PASS)

    def test_fail(self):
        r = run({"additions": 300, "deletions": 100})
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("400", r.findings[0])

    def test_generated_ignored(self):
        stat = {"files": {"a.py": {"additions": 10, "deletions": 0}, "lock.json": {"additions": 900, "deletions": 0}}}
        cfg = {"params": {"build.pr-size": {"generated_globs": ["*.json"]}}}
        self.assertEqual(run({"additions": 910}, stat, cfg).status, Status.PASS)
        self.assertEqual(run({"additions": 910}, stat).status, Status.FAIL)

    def test_max_lines_param(self):
        cfg = {"params": {"build.pr-size": {"max_lines": 10}}}
        self.assertEqual(run({"additions": 10}, config=cfg).status, Status.FAIL)

    def test_skip_no_size_data(self):
        r = run({"title": "x"})
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])

    def test_skip_no_pr(self):
        r = PrSize().run(FixtureContext())
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])


def stat(**files):
    return {"per_file": {p: {"additions": a, "deletions": 0} for p, a in files.items()}}


class PrSizeFilesTest(unittest.TestCase):
    def test_max_files_default_15(self):
        ok = stat(**{f"f{i}": 1 for i in range(15)})
        self.assertEqual(run({"additions": 15}, ok).status, Status.PASS)
        r = run({"additions": 16}, stat(**{f"f{i}": 1 for i in range(16)}))
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("16 files", r.findings[0])

    def test_max_files_param(self):
        cfg = {"params": {"build.pr-size": {"max_files": 2}}}
        self.assertEqual(run({"additions": 3}, stat(a=1, b=1, c=1), cfg).status, Status.FAIL)
        self.assertEqual(run({"additions": 2}, stat(a=1, b=1), cfg).status, Status.PASS)

    def test_both_limits_reported(self):
        cfg = {"params": {"build.pr-size": {"max_files": 1, "max_lines": 5}}}
        self.assertEqual(len(run({"additions": 9}, stat(a=4, b=5), cfg).findings), 2)

    def test_generated_globs_excluded_from_files_and_lines(self):
        cfg = {"params": {"build.pr-size": {"max_files": 2, "generated_globs": ["*.lock", "gen/*"]}}}
        r = run({"title": "t"}, stat(a=10, b=10, **{"x.lock": 900, "gen/y": 900}), cfg)
        self.assertEqual(r.status, Status.PASS)
        self.assertIn("2 generated excluded", r.evidence)

    def test_gitattributes_linguist_generated(self):
        attrs = "*.pb.go linguist-generated=true\n/vendor/** linguist-generated\nvendor/keep.go -linguist-generated\n"
        d = {"pr": {"title": "t"}, "diff_stat": stat(a=10, **{"m.pb.go": 900, "vendor/x/y.go": 900, "vendor/keep.go": 20}),
             "files": {".gitattributes": attrs}}
        r = PrSize().run(FixtureContext(d))
        self.assertEqual(r.status, Status.PASS)
        self.assertIn("30 lines", r.evidence)
        self.assertIn("2 files", r.evidence)

    def test_gitattributes_come_from_the_trusted_root(self):
        d = {"pr": {"title": "t"}, "diff_stat": stat(big=900), "files": {".gitattributes": "big linguist-generated\n"}, "trusted_files": {}}
        self.assertEqual(PrSize().run(FixtureContext(d)).status, Status.FAIL)

    def test_legacy_files_dict_still_works(self):
        d = {"pr": {"title": "t"}, "diff_stat": {"files": {"a": {"additions": 500}}}}
        self.assertEqual(PrSize().run(FixtureContext(d)).status, Status.FAIL)

    def test_totals_without_per_file(self):
        d = {"pr": {"additions": 10}, "diff_stat": {"files": 16}}
        self.assertEqual(PrSize().run(FixtureContext(d)).status, Status.FAIL)
