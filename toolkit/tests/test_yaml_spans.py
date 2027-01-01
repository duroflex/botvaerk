"""The reader that says where each value stands (#541)."""
import glob
import os
import unittest

from botvaerk_checks.lib import yaml_spans
from botvaerk_checks.lib.yaml_spans import Unreadable, child, load, word

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class YamlSpans(unittest.TestCase):
    def test_block_flow_and_quoted_forms_give_the_same_values_and_their_places(self):
        for text in ("a:\n  uses: x/y@1\n  with:\n    ref: '2'   # c\n", "a: {uses: x/y@1, with: {ref: '2'}}\n",
                     '{"a": {"uses": "x/y@1",\n "with": {"ref": "2"}}}', '\ufeff---\n"a":\n    "uses": "x/y@1"\n    with: {ref: "2"}\n'):
            doc = load(text)
            uses, ref = child(doc, "a", "uses"), child(doc, "a", "with", "ref")
            self.assertEqual((word(uses), word(ref)), ("x/y@1", "2"), text)
            self.assertEqual(text[uses.start:uses.end], "x/y@1")
            self.assertEqual(text[ref.start:ref.end], "2")

    def test_steps_and_block_scalars(self):
        text = "steps:\n- uses: a\n- run: |\n    echo # kept\n\n    echo: b\n  name: n\n- x\nlast: [1, 2]\n"
        self.assertEqual(word(child(load('{\n\t"a": "1"\n}'), "a")), "1")  # JSON indented with tabs
        steps = child(load(text), "steps")
        self.assertIn("echo: b", word(child(steps[1], "run")))
        self.assertEqual([word(child(steps[1], "name")), word(steps[2])], ["n", "x"])
        self.assertEqual(word(child(load(text), "last")[1]), "2")

    def test_what_it_is_unsure_of_is_refused(self):
        for text in ("a: &x 1", "a: *x", "a: !t 1", "a: one\n  two", "a: 'one\n  two'", "a:\n\tb: 1", "a: 1\na: 2",
                     "a: 1\n---\nb: 2", "a: {b: 1", "a: {<<: x}\nb:\n  <<: y"):
            with self.assertRaises(Unreadable, msg=text):
                load(text)

    def test_every_workflow_and_json_file_of_this_repository_is_read(self):
        paths = glob.glob(os.path.join(REPO, ".github", "workflows", "*.yml")) + glob.glob(os.path.join(REPO, ".botvaerk", "*.json"))
        self.assertTrue(paths)
        for path in paths:
            with open(path, encoding="utf-8") as f:
                self.assertIsNotNone(yaml_spans.load(f.read()), path)


if __name__ == "__main__":
    unittest.main()
