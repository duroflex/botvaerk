"""The tracked files at this repo's root are exactly the kind `.botvaerk/root-files.json` allows."""
import os
import subprocess
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "toolkit"))

from botvaerk_checks.checks import build_root_files as rf  # noqa: E402


class RootFiles(unittest.TestCase):
    def test_tracked_root_entries_are_on_the_allowlist(self):
        with open(os.path.join(ROOT, rf.PATH), encoding="utf-8") as f:
            allow = rf.parse(f.read())
        self.assertIsNotNone(allow, f"{rf.PATH} is not valid")
        out = subprocess.run(["git", "-C", ROOT, "ls-files", "-z"], capture_output=True, text=True, check=True).stdout
        unlisted = sorted({p.split("/", 1)[0] for p in out.split("\0") if p} - allow)
        self.assertEqual(unlisted, [], f"not on the allowlist in {rf.PATH}: move them, or add them on purpose")


if __name__ == "__main__":
    unittest.main()
