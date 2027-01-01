"""The reader that says where each value stands (#544)."""
import glob
import os
import random
import unittest

from botvaerk_checks.lib import yaml_spans
from botvaerk_checks.lib.yaml_spans import Unreadable, child, load, word

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


WORDS = ["a", "x/y@1", "b c", "a:b", "2", "${V}", "é#f", "-x"]


def plain(node):
    """The loaded tree as dicts, lists and strings."""
    if isinstance(node, dict):
        return {key: plain(value) for key, (_, value) in node.items()}
    if isinstance(node, list):
        return [plain(x) for x in node]
    return node.value if isinstance(node, yaml_spans.Scalar) else node


def generate(rand, depth):
    kind = rand.randrange(3 if depth < 3 else 1)
    if kind == 0:
        return rand.choice(WORDS)
    if kind == 1:
        return [generate(rand, depth + 1) for _ in range(rand.randrange(1, 4))]
    return {key: generate(rand, depth + 1) for key in rand.sample(["uses", "with", "run", "k-1"], rand.randrange(1, 4))}


def flow(rand, value):
    if isinstance(value, list):  # a map of one pair may stand in a list without its braces
        return "[" + ", ".join(flow(rand, x)[1:-1] if isinstance(x, dict) and len(x) == 1 and rand.random() < 0.5
                               else flow(rand, x) for x in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{k}: {flow(rand, v)}" for k, v in value.items()) + "}"
    return rand.choice(["'{}'", '"{}"'] if "$" in value else ["{}", "'{}'", '"{}"']).format(value)


def emit(rand, value, indent):
    """`value` as a YAML block at `indent`, with flow and quoted forms mixed in."""
    pad = " " * indent
    if isinstance(value, str) or rand.random() < 0.3:
        return pad + flow(rand, value)
    out = []
    for key, item in value.items() if isinstance(value, dict) else ((None, x) for x in value):
        head = pad + ("-" if key is None else f"{key}:")
        if isinstance(item, str) or rand.random() < 0.3:
            out.append(f"{head} {flow(rand, item)}" + rand.choice(["", "  # c: d"]))
        elif key is None and rand.random() < 0.5:
            out.append(head + " " + emit(rand, item, indent + 2).lstrip(" "))
        else:
            out.append(head + "\n" + emit(rand, item, indent + 2))
    return "\n".join(out)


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

    def test_no_value_is_lost(self):
        self.assertEqual(plain(load("steps: [uses: a/b@1, run: x, y, k: ]")), {"steps": [{"uses": "a/b@1"}, {"run": "x"}, "y", {"k": None}]})
        self.assertEqual(plain(load("- a # note: x\n- 'b': c")), ["a", {"b": "c"}])
        self.assertEqual([plain(load(x)) for x in ("---#a", " ---", "---\na")], ["---#a", "---", "a"])

    def test_generated_documents_read_back_as_written(self):
        rand = random.Random(544)
        for _ in range(1500):
            value = generate(rand, 0)
            text = emit(rand, value, 0) + "\n"
            self.assertEqual(plain(load(text)), value, text)

    def test_mangled_text_is_read_or_refused_and_nothing_else(self):
        rand = random.Random(545)
        pieces = ["a", "b", ":", ": ", " ", "\n", "\n  ", "- ", "[", "]", "{", "}", ",", "'", '"', "#", " #", "|", ">", "&", "*", "?", "\t", "---"]
        for _ in range(4000):
            text = "".join(rand.choice(pieces) for _ in range(rand.randrange(1, 16)))
            try:
                load(text)
            except Unreadable:
                pass

    def test_what_it_is_unsure_of_is_refused(self):
        for text in ("a: &x 1", "a: *x", "a: !t 1", "a: one\n  two", "a: 'one\n  two'", "a:\n\tb: 1", "a: 1\na: 2",
                     "a: 1\n---\nb: 2", "a: {b: 1", "a: {<<: x}\nb:\n  <<: y", "- a #b: c\n  d", "a: b: c", "a: - b", "a: |x\n  b",
                     "- a\n b", "a: x\rb: y", '{"u\\x73es": 1}', "[? a: b]", "[a, - b]", "a: , b", "'''-': 1", "-: !: ", "{a\n  :b}"):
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
