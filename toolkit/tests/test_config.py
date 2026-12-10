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

    def test_unknown_keys_are_ignored_and_listed(self):
        c = Config({"zeta": 1, "release_sources": [], "owner": "dad", "params": {"a.b": {"n": 3}},
                    "waivers": {"a.*": "why"}})
        self.assertEqual(c.unknown_keys, ["release_sources", "zeta"])
        self.assertEqual((c.owner, c.params("a.b"), c.waiver("a.c")), ("dad", {"n": 3}, "why"))

    def test_no_unknown_keys_by_default(self):
        self.assertEqual(Config().unknown_keys, [])
        self.assertEqual(Config({"owner": "x"}).unknown_keys, [])

    def test_non_object_config_is_config_error(self):
        for bad, name in (([1, 2], "list"), ("x", "str"), ([], "list"), (0, "int")):
            with self.assertRaisesRegex(ConfigError, f"config must be a JSON object, got {name}"):
                Config(bad)
        self.assertEqual(Config(None).owner, "")

    def test_non_object_params_and_waivers_are_config_errors(self):
        with self.assertRaisesRegex(ConfigError, "params must be a JSON object, got list"):
            Config({"params": [1]})
        with self.assertRaisesRegex(ConfigError, "waivers must be a JSON object, got str"):
            Config({"waivers": "x"})

    def test_profile_sections(self):
        p = Profile(PROFILE)
        self.assertEqual(p.bullets("Required headings"), ["Why", "What", "deep"])
        self.assertEqual(p.section("Other"), "text")
        self.assertIsNone(p.section("Missing"))
        self.assertEqual(p.section("Nested"), "- deep")
