"""The workflows that grep the engine's summary line accept warnings and still fail on failures."""
import os
import re
import unittest

WORKFLOWS = os.path.join(os.path.dirname(__file__), "..", "..", ".github", "workflows")
# file -> number of summary greps in it
FILES = {"reusable-toolkit-doctor.yml": 2, "reusable-toolkit-pr.yml": 1}


def patterns():
    for name, count in FILES.items():
        with open(os.path.join(WORKFLOWS, name), encoding="utf-8") as f:
            found = re.findall(r"grep -Eq '([^']*checks,[^']*)'", f.read())
        assert len(found) == count, f"{name}: expected {count} summary greps, found {len(found)}"
        for i, pattern in enumerate(found):
            yield f"{name}#{i}", pattern


def passes(pattern, output):
    # like grep: true when any line matches
    return any(re.search(pattern, line) for line in output.splitlines())


class SummaryGrep(unittest.TestCase):
    def test_zero_failed_passes_with_and_without_warnings(self):
        for where, pattern in patterns():
            for out in ("53 checks, 0 failed", "53 checks, 0 failed, 1 warnings"):
                with self.subTest(where=where, out=out):
                    self.assertTrue(passes(pattern, out))

    def test_failed_or_missing_summary_fails(self):
        for where, pattern in patterns():
            for out in ("53 checks, 1 failed", "53 checks, 1 failed, 2 warnings", ""):
                with self.subTest(where=where, out=out):
                    self.assertFalse(passes(pattern, out))
