import contextlib
import io
import unittest

import check_thin_workflows as thin

WF = "on: push\njobs:\n  a:\n    steps:\n      - name: One\n        run: |\n"


def wf(*lines):
    return {"w.yml": WF + "".join(f"          {line}\n" for line in lines)}


class Thin(unittest.TestCase):
    def test_short_shell_with_comments_passes(self):
        self.assertEqual(thin.problems(wf("# gh api x", *["echo a"] * 12, *["# c"] * 9), {}), [])

    def test_long_or_host_calling_shell_fails(self):
        for lines in (["echo a"] * 13, ["gh api x"], ['x=$(gh pr view 1)'], ["curl https://api.github.com/x"],
                      ['curl "$GITHUB_API_URL/x"']):
            found = thin.problems(wf(*lines), {})
            self.assertEqual(len(found), 1, lines)
            self.assertTrue(found[0].startswith("w.yml: a: One: "), found)

    def test_a_listed_step_passes_only_with_a_reason_and_while_it_needs_it(self):
        key = "w.yml: a: One"
        self.assertEqual(thin.problems(wf("gh api x"), {key: "why"}), [])
        self.assertIn("no reason", thin.problems(wf("gh api x"), {key: " "})[0])
        self.assertIn("needs no line", thin.problems(wf("echo"), {key: "why"})[0])

    def test_a_github_script_step_fails_unless_listed(self):
        text = {"w.yml": "jobs:\n  a:\n    steps:\n      - name: One\n        uses: actions/GitHub-Script@abc\n"}
        self.assertIn("github-script", thin.problems(text, {})[0])
        self.assertEqual(thin.problems(text, {"w.yml: a: One": "why"}), [])

    def test_what_cannot_be_read_fails(self):
        for text in ("jobs: {a: {steps: []}}\n", "jobs:\n  a:\n    steps:\n      - {run: gh api x}\n", "a: &x 1\n"):
            self.assertIn("cannot be read", thin.problems({"w.yml": text}, {})[0], text)

    def test_an_unnamed_step_and_a_twin_name(self):
        text = "jobs:\n  a:\n    steps:\n      - run: gh api x\n"
        self.assertIn("w.yml: a: #1: ", thin.problems({"w.yml": text}, {})[0])
        twin = wf("gh api x")["w.yml"] + "      - name: One\n        run: gh api y\n"
        self.assertIn("share this name", thin.problems({"w.yml": twin}, {"w.yml: a: One": "why"})[0])

    def test_this_repository_passes(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = thin.main([])
        self.assertEqual(rc, 0, out.getvalue())


if __name__ == "__main__":
    unittest.main()
