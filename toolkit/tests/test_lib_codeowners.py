import unittest

from botvaerk_checks.lib import codeowners as co


def owner(text, path):
    r = co.owning_rule(co.parse(text), path)
    return r.pattern if r else None


class MatchTest(unittest.TestCase):
    def test_anchored_vs_any_depth(self):
        self.assertTrue(co.matches("/docs", "docs/a.md"))
        self.assertFalse(co.matches("/docs", "x/docs/a.md"))
        self.assertTrue(co.matches("docs", "x/docs/a.md"))
        self.assertTrue(co.matches("*.md", "a/b/c.md"))
        self.assertTrue(co.matches("/README.md", "README.md"))
        self.assertFalse(co.matches("/README.md", "x/README.md"))

    def test_middle_slash_anchors(self):
        self.assertTrue(co.matches("docs/*.md", "docs/a.md"))
        self.assertFalse(co.matches("docs/*.md", "x/docs/a.md"))

    def test_directory_pattern(self):
        self.assertTrue(co.matches("docs/", "docs/a/b.md"))
        self.assertTrue(co.matches("docs/", "x/docs/a.md"))
        self.assertFalse(co.matches("docs/", "docs"))
        self.assertFalse(co.matches("/docs/", "x/docs/a.md"))
        self.assertFalse(co.matches("docs/", "docsx/a.md"))

    def test_star_does_not_cross_slash(self):
        self.assertTrue(co.matches("/docs/*", "docs/a.md"))
        self.assertFalse(co.matches("/docs/*", "docs/sub/a.md"))
        self.assertFalse(co.matches("/a*b", "a/b"))
        self.assertTrue(co.matches("/a?c", "abc"))
        self.assertFalse(co.matches("/a?c", "a/c"))

    def test_double_star_crosses(self):
        self.assertTrue(co.matches("/docs/**", "docs/a/b/c.md"))
        self.assertTrue(co.matches("/a/**/z.md", "a/z.md"))
        self.assertTrue(co.matches("/a/**/z.md", "a/b/c/z.md"))
        self.assertFalse(co.matches("/a/**/z.md", "b/a/z.md"))
        self.assertTrue(co.matches("**/logs", "x/y/logs/a.txt"))
        self.assertTrue(co.matches("*", "any/where.txt"))


class OwnerTest(unittest.TestCase):
    TEXT = "# area: docs\n* @a\n/docs/ @b\n# area: code\n/src/ @c  # trailing\n/src/gen/ \n"

    def test_last_match_wins(self):
        self.assertEqual(owner(self.TEXT, "README.md"), "*")
        self.assertEqual(owner(self.TEXT, "docs/a.md"), "/docs/")
        self.assertEqual(owner("/docs/ @b\n* @a\n", "docs/a.md"), "*")

    def test_rule_without_owner_unowns(self):
        self.assertIsNone(owner(self.TEXT, "src/gen/x.py"))
        self.assertEqual(owner(self.TEXT, "src/x.py"), "/src/")

    def test_areas_from_headers(self):
        areas = {r.pattern: r.area for r in co.parse(self.TEXT)}
        self.assertEqual(areas, {"*": "docs", "/docs/": "docs", "/src/": "code", "/src/gen/": "code"})
        self.assertIsNone(co.parse("/a @x\n# area: b\n/c @x\n")[0].area)

    def test_shared_marker_is_not_part_of_the_name(self):
        text = "# area: docs (shared)\n/docs/ @a\n#Area:  notes   ( SHARED )  \n/n/ @a\n# area: code\n/src/ @a\n"
        self.assertEqual([r.area for r in co.parse(text)], ["docs", "notes", "code"])
        self.assertEqual(co.shared_areas(text), {"docs", "notes"})
        self.assertEqual(co.shared_areas(None), frozenset())

    def test_area_of(self):
        rules = co.parse("/a/ @x\n# area: b\n/c/ @x\n/c/gen/\n")
        self.assertEqual(co.area_of(rules, "a/f"), "/a/")
        self.assertEqual(co.area_of(rules, "c/f"), "b")
        self.assertIsNone(co.area_of(rules, "c/gen/f"))
        self.assertIsNone(co.area_of(rules, "other"))

    def test_section_headers_are_not_rules(self):
        rules = co.parse("[Docs] @a\n^[Optional][2]\n/a @x\n")
        self.assertEqual([r.pattern for r in rules], ["/a"])

    def test_comments_and_blanks_ignored(self):
        self.assertEqual(len(co.parse("# note\n\n  # indented\n/a @x\n")), 1)

    def test_locate_order(self):
        files = {"CODEOWNERS": "r", "docs/CODEOWNERS": "d"}
        self.assertEqual(co.locate(files.get), ("CODEOWNERS", "r"))
        files[".github/CODEOWNERS"] = "g"
        self.assertEqual(co.locate(files.get), (".github/CODEOWNERS", "g"))
        self.assertEqual(co.locate({}.get), (None, None))
        self.assertEqual(co.locate({".gitea/CODEOWNERS": "t", ".gitlab/CODEOWNERS": "l"}.get), (".gitlab/CODEOWNERS", "l"))
        for path in (".gitea/CODEOWNERS", ".forgejo/CODEOWNERS", ".bitbucket/CODEOWNERS"):
            self.assertEqual(co.locate({path: "x"}.get), (path, "x"))

    def test_touched_paths_skip_removed_and_old_names(self):
        ch = [{"filename": "a"}, {"filename": "gone", "status": "removed"}, {"filename": "new", "status": "renamed", "previous_filename": "old"}]
        self.assertEqual(co.touched_paths(ch, ["a", "gone", "new", "old"]), ["a", "new"])
        self.assertEqual(co.touched_paths([], ["b", "a"]), ["a", "b"])
