"""Every tracked file of this repo has an owner in .github/CODEOWNERS (`build.codeowners-complete` judges only a PR's
own files)."""
import os
import subprocess
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "toolkit"))

from botvaerk_checks.lib import codeowners as co  # noqa: E402


class Codeowners(unittest.TestCase):
    def test_every_tracked_file_has_an_owner(self):
        with open(os.path.join(ROOT, co.LOCATIONS[0]), encoding="utf-8") as f:
            rules = co.parse(f.read())
        out = subprocess.run(["git", "-C", ROOT, "ls-files", "-z"], capture_output=True, text=True, check=True).stdout
        self.assertEqual(co.unowned(rules, [p for p in out.split("\0") if p]), [])


if __name__ == "__main__":
    unittest.main()
