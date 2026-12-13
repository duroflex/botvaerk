import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_next_mergeable import NextMergeable
from botvaerk_checks.context.fixture import FixtureContext
from botvaerk_checks.context.github import GhNotFound, GitHubContext

CFG = {"params": {"build.next-mergeable": {"integration_branch": "next"}}}


def f(name, status="modified", prev=None):
    d = {"filename": name, "status": status}
    if prev:
        d["previous_filename"] = prev
    return d


def run(mine, theirs, config=CFG, base="main", head="claude/fix-1-x", compare=True):
    data = {"pr": {"head_ref": head, "base_ref": base}, "pr_file_changes": mine, "config": config}
    if compare:
        data["compare_files"] = {"main...next": theirs}
    return NextMergeable().run(FixtureContext(data))


class NextMergeableTest(unittest.TestCase):
    def test_563_rename_of_a_file_next_modified_fails(self):
        r = run([f("tests/test_x.py", "renamed", "scripts/test_x.py")], [f("scripts/test_x.py")])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("scripts/test_x.py", r.findings[0])
        self.assertIn("409", r.findings[0])
        self.assertIn("normal PR", r.findings[0])

    def test_delete_of_a_file_next_changed_fails(self):
        self.assertEqual(run([f("a.py", "removed")], [f("a.py")]).status, Status.FAIL)

    def test_rename_of_a_file_next_renamed_fails(self):
        self.assertEqual(run([f("c.py", "renamed", "a.py")], [f("b.py", "renamed", "a.py")]).status, Status.FAIL)

    def test_modify_of_a_file_next_changed_warns(self):
        r = run([f("a.py")], [f("a.py")])
        self.assertEqual(r.status, Status.WARN)
        self.assertIn("a.py", r.findings[0])

    def test_rename_of_an_untouched_file_passes(self):
        self.assertEqual(run([f("b.py", "renamed", "a.py"), f("z.py", "removed")], [f("other.py")]).status, Status.PASS)

    def test_added_on_one_side_only_passes(self):
        self.assertEqual(run([f("a.py", "added")], [f("other.py", "added")]).status, Status.PASS)

    def test_added_on_both_sides_warns(self):
        r = run([f("a.py", "added")], [f("a.py", "added")])
        self.assertEqual(r.status, Status.WARN)
        self.assertIn("add/add", r.findings[0])

    def test_modify_of_a_file_next_deleted_fails(self):
        r = run([f("a.py")], [f("a.py", "removed")])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("a.py", r.findings[0])

    def test_modify_of_a_file_next_renamed_away_fails(self):
        self.assertEqual(run([f("a.py")], [f("b.py", "renamed", "a.py")]).status, Status.FAIL)

    def test_compare_at_the_300_file_cap_warns(self):
        r = run([f("z.py")], [f(f"d/{i}.py") for i in range(300)])
        self.assertEqual(r.status, Status.WARN)
        self.assertIn("300", r.findings[0])
        self.assertEqual(run([f("z.py")], [f(f"d/{i}.py") for i in range(299)]).status, Status.PASS)

    def test_fail_wins_over_warn(self):
        r = run([f("a.py"), f("c.py", "removed")], [f("a.py"), f("c.py")])
        self.assertEqual(r.status, Status.FAIL)

    def test_no_integration_branch_passes_with_note(self):
        for cfg in (None, {"params": {"build.next-mergeable": {}}}):
            r = run([f("a.py", "removed")], [f("a.py")], cfg)
            self.assertEqual(r.status, Status.PASS)
            self.assertIn("no integration_branch", r.evidence)

    def test_other_bases_and_the_release_pr_are_not_checked(self):
        self.assertEqual(run([f("a.py", "removed")], [f("a.py")], base="next").status, Status.PASS)
        self.assertEqual(run([f("a.py", "removed")], [f("a.py")], head="next").status, Status.PASS)

    def test_custom_default_branch(self):
        cfg = {"params": {"build.next-mergeable": {"integration_branch": "next", "default_branch": "trunk"}}}
        data = {"pr": {"head_ref": "x", "base_ref": "trunk"}, "pr_file_changes": [f("a", "removed")],
                "compare_files": {"trunk...next": [f("a")]}, "config": cfg}
        self.assertEqual(NextMergeable().run(FixtureContext(data)).status, Status.FAIL)

    def test_unreadable_compare_skips(self):
        self.assertEqual(run([f("a.py", "removed")], [], compare=False).status, Status.SKIP)

    def test_malformed_param_fails(self):
        cfg = {"params": {"build.next-mergeable": {"integration_branch": 5}}}
        self.assertEqual(run([], [], cfg).status, Status.FAIL)

    def test_many_files_are_shortened(self):
        names = [f"d/{i}.py" for i in range(8)]
        r = run([f(n, "removed") for n in names], [f(n) for n in names])
        self.assertIn("and 3 more", r.findings[0])


class GithubFacetsTest(unittest.TestCase):
    def ctx(self, table):
        def gh(path):
            for k, v in table.items():
                if path.startswith(k):
                    if isinstance(v, Exception):
                        raise v
                    return v
            raise AssertionError(path)
        return GitHubContext("o/n", 5, gh=gh)

    def test_pr_files_keep_status_and_previous_name(self):
        c = self.ctx({"repos/o/n/pulls/5/files": [
            {"filename": "b", "status": "renamed", "previous_filename": "a", "sha": "x"}, {"filename": "c", "status": "added"}]})
        self.assertEqual(c.pr_file_changes, [f("b", "renamed", "a"), f("c", "added")])

    def test_compare_files_reads_the_three_dot_range(self):
        c = self.ctx({"repos/o/n/compare/main...next": {"files": [{"filename": "a", "status": "modified"}]}})
        self.assertEqual(c.compare_files("main", "next"), [f("a")])

    def test_compare_of_a_missing_branch_is_none(self):
        c = self.ctx({"repos/o/n/compare/": GhNotFound("404")})
        self.assertIsNone(c.compare_files("main", "next"))


if __name__ == "__main__":
    unittest.main()
