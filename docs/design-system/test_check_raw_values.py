import json
import os
import tempfile
import unittest

import check_raw_values as c


class ScanLineTests(unittest.TestCase):
    def test_hex_and_functions(self):
        self.assertTrue(c.scan_line("color: #fff;"))
        self.assertTrue(c.scan_line("background: #12345678;"))
        self.assertTrue(c.scan_line("color: rgb(1, 2, 3);"))
        self.assertTrue(c.scan_line("color: hsla(10, 20%, 30%, .5);"))

    def test_tokens_pass(self):
        for line in ("color: var(--color-text-default);", "font-size: var(--font-size-base);",
                     "font-family: var(--font-body);", "box-shadow: var(--elevation-card);",
                     "box-shadow: none;", "a#section { margin: 0; }", "href='#top'"):
            self.assertEqual(c.scan_line(line), [], line)

    def test_font_and_shadow(self):
        self.assertTrue(c.scan_line("font-size: 14px;"))
        self.assertTrue(c.scan_line("font-size: 1.25rem;"))
        self.assertTrue(c.scan_line("font-family: Arial, sans-serif;"))
        self.assertTrue(c.scan_line("box-shadow: 0 2px 4px black;"))
        self.assertTrue(c.scan_line("style={{ fontSize: 14 }}"))
        self.assertTrue(c.scan_line("style={{ fontFamily: 'Inter' }}"))


class ScanDirTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, text):
        p = os.path.join(self.root, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)
        return p

    def test_clean_exit_0(self):
        self.write("a.css", "a { color: var(--c); }\n")
        self.assertEqual(c.main(["x", self.root]), 0)

    def test_findings_exit_1(self):
        self.write("a.css", "a { color: #fff; }\n")
        self.assertEqual(c.main(["x", self.root]), 1)

    def test_raw_ok_marker(self):
        self.write("a.css", "a { color: #fff; } /* raw-ok: brand logo */\n")
        self.assertEqual(c.main(["x", self.root]), 0)

    def test_raw_ok_needs_reason(self):
        self.write("a.css", "a { color: #fff; } /* raw-ok: */\n")
        self.assertEqual(c.main(["x", self.root]), 1)

    def test_token_named_files_skipped(self):
        self.write("tokens.css", ":root { --c: #fff; }\n")
        self.assertEqual(c.main(["x", self.root]), 0)
        self.write("other.css", "a { color: #000; }\n")
        self.assertEqual(c.main(["x", self.root]), 1)

    def test_explicit_tokens_file_skipped(self):
        p = self.write("theme/vars.css", ":root { --c: #000; }\n")
        self.assertEqual(c.main(["x", self.root, "--tokens", p]), 0)

    def test_other_extensions_ignored(self):
        self.write("notes.md", "color: #fff\n")
        self.write("node_modules/x/a.css", "a { color: #fff; }\n")
        self.assertEqual(c.main(["x", self.root]), 0)

    def test_usage_errors(self):
        self.assertEqual(c.main(["x"]), 2)
        self.assertEqual(c.main(["x", os.path.join(self.root, "missing")]), 2)
        self.assertEqual(c.main(["x", self.root, "--tokens"]), 2)


class ExampleTokensTests(unittest.TestCase):
    def test_example_is_valid_w3c_shape(self):
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, "tokens.example.json")) as f:
            data = json.load(f)

        def leaves(node, inherited=None):
            t = node.get("$type", inherited)
            if "$value" in node:
                yield node, t
            else:
                for k, v in node.items():
                    if not k.startswith("$"):
                        yield from leaves(v, t)

        found = list(leaves(data))
        self.assertTrue(found)
        for tok, t in found:
            self.assertIn("$description", tok)
            self.assertTrue(t)


if __name__ == "__main__":
    unittest.main()
