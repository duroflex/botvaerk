import json
import os
import tempfile
import unittest

from botvaerk_checks.config import Config, ConfigError, Profile

PROFILE = """# Profile
## Required headings
- Why
* What

### Nested
- deep
## Other
text
"""


class ConfigTest(unittest.TestCase):
    def test_missing_files_are_empty(self):
        c = Config.load("/nonexistent/config.json")
        self.assertEqual((c.owner, c.params("x"), c.waiver("x")), ("", {}, None))
        p = Profile.load("/nonexistent/profile.md")
        self.assertEqual((p.section("a"), p.bullets("a")), (None, []))

    def test_load_and_params(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            json.dump({"owner": "dad", "params": {"a.b": {"n": 3}}, "waivers": {"a.*": "why"}}, open(path, "w"))
            c = Config.load(path)
        self.assertEqual((c.owner, c.params("a.b"), c.waiver("a.c"), c.waiver("z.c")), ("dad", {"n": 3}, "why", None))

    def test_duplicate_keys_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            with open(path, "w") as f:
                f.write('{"owner": "a", "owner": "b"}')
            with self.assertRaisesRegex(ConfigError, "duplicate key 'owner'"):
                Config.load(path)

    def test_unknown_key_fails(self):
        with self.assertRaises(ConfigError) as cm:
            Config({"ownr": "x"})
        self.assertIn("ownr", str(cm.exception))

    def test_profile_sections(self):
        p = Profile(PROFILE)
        self.assertEqual(p.bullets("Required headings"), ["Why", "What", "deep"])
        self.assertEqual(p.section("Other"), "text")
        self.assertIsNone(p.section("Missing"))
        self.assertEqual(p.section("Nested"), "- deep")


class GitGuardKeysTest(unittest.TestCase):
    def test_git_guard_keys_are_accepted_and_stored(self):
        c = Config({"owner": "dad", "protected_branches": ["main"], "branch_prefix": "claude/", "allowed_types": ["feat"]})
        self.assertEqual(c.git_guard, {"protected_branches": ["main"], "branch_prefix": "claude/", "allowed_types": ["feat"]})
        self.assertEqual(c.owner, "dad")
