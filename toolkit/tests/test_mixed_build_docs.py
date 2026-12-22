# The process rule against mixed-model builds must stay in the docs that describe `Built by:`.
import os
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
RULE = "avoid mixed-model builds"
FILES = ("plugins/botvaerk/skills/qa/SKILL.md", "toolkit/docs/trunk-flow.md", "docs/how-it-works.md")


class MixedBuildDocsTest(unittest.TestCase):
    def test_rule_is_documented(self):
        for rel in FILES:
            with self.subTest(file=rel):
                with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
                    text = " ".join(f.read().lower().split())
                self.assertIn(RULE, text)
                self.assertIn("builder subagent", text)
                self.assertIn("never rewrite or hide a", text)
