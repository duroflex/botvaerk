# The two sub-agent briefs stay short and complete.
import os
import re
import unittest

PATH = os.path.join(os.path.dirname(__file__), "..", "..", "plugins", "botvaerk", "skills", "flow", "references", "briefs.md")
PARTS = {
    "Builder": ("It is the spec", "worktree", "branch", "Read [files]", "Read nothing else unless you must", "Design:",
                "public repo rules", "No new packages", "only these files", "Do not push", "Run [commands]",
                "re-run only what failed", "[commit trailers]", "under 100 words: what changed, results, doubts"),
    "Reviewer or QA": ("PR [#N]", "[full sha]", "The spec is", "git diff", "[files]", "Read nothing else unless you must",
                       "from real runs", "Attack", "Run [commands]", "Re-run only what failed", "[report file]",
                       "[lint command]", "QA by:", "Built by:", "Reviewed head:", "You change no code",
                       "only the new commit and what it can affect", "under 100 words"),
}


class BriefsTest(unittest.TestCase):
    def test_each_brief_is_short_and_complete(self):
        with open(PATH, encoding="utf-8") as f:
            briefs = dict(re.findall(r"^## ([^\n]+)\n\n```\n(.*?)^```$", f.read(), re.S | re.M))
        self.assertEqual(sorted(briefs), sorted(PARTS))
        for name, parts in PARTS.items():
            with self.subTest(brief=name):
                self.assertLessEqual(len(briefs[name].split()), 200)
                for part in parts:
                    self.assertIn(part, briefs[name])


if __name__ == "__main__":
    unittest.main()
