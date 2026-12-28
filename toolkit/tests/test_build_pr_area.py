import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_pr_area import PrArea
from botvaerk_checks.context.fixture import FixtureContext

OWNERS = """# area: docs
/docs/ @own
*.md @own
# area: code
/src/ @own
/lib/ @own
/solo/ @own
"""


def run(changed, body="", owners=OWNERS):
    files = {".github/CODEOWNERS": owners} if owners is not None else {}
    return PrArea().run(FixtureContext({"pr": {"body": body}, "changed_files": changed, "files": files}))


class PrAreaTest(unittest.TestCase):
    def test_pass_one_area(self):
        self.assertEqual(run(["src/a.py", "src/b.py"]).status, Status.PASS)

    def test_rules_under_one_header_are_one_area(self):
        self.assertEqual(run(["src/a.py", "lib/b.py"]).status, Status.PASS)
        self.assertEqual(run(["docs/a.md", "README.md"]).status, Status.PASS)

    def test_fail_lists_areas_and_files(self):
        r = run(["src/a.py", "docs/a.md"])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("code: src/a.py", r.findings[0])
        self.assertIn("docs: docs/a.md", r.findings[0])
        self.assertIn("Area override", r.findings[0])

    def test_headerless_rule_is_its_own_area(self):
        r = run(["a/x", "b/y"], owners="/a/ @o\n/b/ @o\n")
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("/a/: a/x", r.findings[0])

    def test_last_match_wins_picks_the_area(self):
        # README.md is owned by the last matching rule (*.md, area docs), not by an earlier one
        self.assertEqual(run(["README.md", "docs/a.md"], owners="/README.md @o\n# area: d\n*.md @o\n/docs/ @o\n").status, Status.PASS)

    def test_override_with_reason_passes(self):
        r = run(["src/a.py", "docs/a.md"], "text\nArea override: rename touches both\n")
        self.assertEqual(r.status, Status.PASS)
        self.assertIn("rename touches both", r.evidence)

    def test_override_without_reason_fails(self):
        self.assertEqual(run(["src/a.py", "docs/a.md"], "Area override:   \n").status, Status.FAIL)
        self.assertEqual(run(["src/a.py", "docs/a.md"], "Area override:\nbecause\n").status, Status.FAIL)

    def test_override_must_be_its_own_line(self):
        self.assertEqual(run(["src/a.py", "docs/a.md"], "see Area override: x").status, Status.FAIL)

    def test_labels_are_not_read(self):
        ctx = FixtureContext({"pr": {"body": "", "labels": ["area:docs"]}, "issue": {"labels": ["area:toolkit"]},
                              "changed_files": ["src/a.py", "docs/a.md"], "files": {"CODEOWNERS": OWNERS}})
        self.assertEqual(PrArea().run(ctx).status, Status.FAIL)

    def test_unowned_files_are_ignored(self):
        self.assertEqual(run(["src/a.py", "other.txt"]).status, Status.PASS)

    def test_shared_area_never_counts(self):
        owners = OWNERS.replace("# area: docs", "# area: docs (shared)")
        r = run(["src/a.py", "docs/a.md"], owners=owners)
        self.assertEqual(r.status, Status.PASS)
        self.assertIn("shared ['docs']", r.evidence)
        self.assertEqual(run(["docs/a.md", "README.md"], owners=owners).status, Status.PASS)

    def test_shared_files_do_not_hide_two_areas(self):
        owners = OWNERS + "# area: web\n/web/ @own\n# area: notes (shared)\n/notes/ @own\n"
        r = run(["src/a.py", "web/b.js", "notes/n.txt"], owners=owners)
        self.assertEqual(r.status, Status.FAIL)
        self.assertNotIn("notes/n.txt", r.findings[0])

    def test_skip_no_codeowners(self):
        r = run(["a"], owners=None)
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])

    def test_areas_come_from_the_trusted_base_not_the_head(self):
        merged = "# area: all\n/src/ @own\n/docs/ @own\n"
        data = {"pr": {"body": ""}, "changed_files": ["src/a.py", "docs/a.md"],
                "files": {"CODEOWNERS": merged}, "trusted_files": {"CODEOWNERS": OWNERS}}
        r = PrArea().run(FixtureContext(data))
        self.assertEqual(r.status, Status.FAIL)  # the head merged the areas; the base still splits them
        self.assertIn("code: src/a.py", r.findings[0])
        data.update(files={"CODEOWNERS": OWNERS}, trusted_files={"CODEOWNERS": merged})
        self.assertEqual(PrArea().run(FixtureContext(data)).status, Status.PASS)

    def test_codeowners_added_by_the_pr_skips(self):
        data = {"pr": {"body": ""}, "changed_files": ["src/a.py", "docs/a.md"], "files": {"CODEOWNERS": OWNERS}, "trusted_files": {}}
        r = PrArea().run(FixtureContext(data))
        self.assertEqual(r.status, Status.SKIP)
        self.assertIn("trusted base", r.findings[0])

    def test_skip_no_pr(self):
        self.assertEqual(PrArea().run(FixtureContext()).status, Status.SKIP)
