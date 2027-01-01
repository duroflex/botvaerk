"""Tests for check_old_names.py. The old names are taken from the table, so this file holds none."""
import unittest

import check_old_names as check

TABLE = check.load()
OLD = {e["old"]: e["new"] for e in TABLE["renames"]}


class Findings(unittest.TestCase):
    def test_each_old_name_is_found_in_text_and_in_a_path(self):
        for old, new in OLD.items():
            with self.subTest(old=old):
                found = check.findings({"docs/a.md": f"see {old}bot here" if old.endswith("_") else f"see {old} here"}, TABLE)
                self.assertTrue(any(f"old name `{old}`, write `{new}`" in f for f in found), found)
        path = "toolkit/" + next(o for o in OLD if o.startswith("botvaerk")) + "/a.py"
        self.assertTrue(check.findings({path: ""}, TABLE))

    def test_ordinary_uses_of_next_pass(self):
        text = ("the next run; the next bot run; next: do it; a `next` branch; next(iter(x)); --next flag; "
                "wake at its next wake; NEXT_STEP; next-test/1; nextbot; the next bottle")
        self.assertEqual(check.findings({"docs/a.md": text}, TABLE), [])

    def test_history_and_allowed_files_are_left_out(self):
        old = next(iter(OLD))
        for path in ("CHANGELOG.md", "changelog.d/1-x.md", "docs/adr/0001-x.md", *TABLE["allowed"]):
            self.assertEqual(check.findings({path: old}, TABLE), [], path)
        self.assertTrue(check.findings({"docs/changelog.d.md": old}, TABLE))

    def test_the_repository_is_clean(self):
        self.assertEqual(check.findings(check.tracked(), TABLE), [])


if __name__ == "__main__":
    unittest.main()
