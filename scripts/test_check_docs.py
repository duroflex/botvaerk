"""check_docs finds each kind of stale fact, and this repository has none."""
import os
import tempfile
import unittest

import check_docs

GOOD = ("A software factory. GitHub is the only plug-in. Apache 2.0. Contributions by invitation only.\n"
        "There is no promise of an answer.\n\nThe run says `31 checks, 7 failed`.\n\n```\n41 checks, 8 failed\n```\n")


def findings(**texts):
    files = {"README.md": GOOD, "docs/quick-start.md": "Start.\n", "docs/adr/0001-a.md": "ADR 0001\n",
             "docs/proof.md": "62 checks\n"}
    files.update({k.replace("__", "/").replace("_md", ".md"): v for k, v in texts.items()})
    with tempfile.TemporaryDirectory() as root:
        for path, text in files.items():
            os.makedirs(os.path.dirname(os.path.join(root, path)), exist_ok=True)
            with open(os.path.join(root, path), "w", encoding="utf-8") as f:
                f.write(text)
        return check_docs.problems(root)


class CheckDocsTest(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(findings(), [])

    def test_counts(self):
        found = findings(docs__why_md="We have 47 checks\nand 1,304 engine tests.\n")
        self.assertEqual([f.split(": ")[0] for f in found], ["docs/why.md:1", "docs/why.md:2"])

    def test_missing_adr(self):
        self.assertEqual(findings(docs__why_md="See ADR 0889.\n"), ["docs/why.md:1: there is no docs/adr/0889-*.md"])

    def test_retired_flow(self):
        found = findings(README_md=GOOD + "Merge into `next`, then a release candidate.\n")
        self.assertEqual(len(found), 2)
        self.assertEqual(len(check_docs.hits(check_docs.RETIRED, "the next flow, the next step, rc/2026")), 2)

    def test_readme_statements(self):
        self.assertEqual(len(findings(README_md="Hello.\n")), len(check_docs.REQUIRED))

    def test_this_repository(self):
        self.assertEqual(check_docs.problems(check_docs.ROOT), [])


if __name__ == "__main__":
    unittest.main()
