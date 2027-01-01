"""The proof page: only engine steps count, the newest verdict wins, and the page says what was not seen."""
import contextlib
import io
import json
import os
import tempfile
import unittest

import proof_page


def step(command, *lines):
    return [f"##[group]Run {command.splitlines()[0]}", *command.splitlines(), "##[endgroup]", *lines]


def log(*steps):
    return "\n".join(f"2027-01-01T00:00:00.0000000Z {line}" for s in steps for line in s)


def row(check, verdict, findings=""):
    return f"| {check} | developer | {verdict} | {findings} |  |"


ENGINE = "python3 -m botvaerk_checks run --event pr"
TESTS = "python3 -m unittest discover -s scripts"


class ParseTest(unittest.TestCase):
    def test_rows_count_only_in_engine_steps(self):
        text = log(step(TESTS, row("build.plan", "PASS"), "Ran 7 tests in 1.0s", "Ran 3 tests in 0.1s"),
                   step("set -o pipefail\n" + ENGINE, row("build.pr-title", "FAIL", "a \\| b"), row("build.a11y", "SKIP")))
        self.assertEqual(proof_page.verdicts(text), {"build.pr-title": "FAIL"})
        self.assertEqual(proof_page.tests_run(text), 3)


class PageTest(unittest.TestCase):
    def page(self):
        def run(i, day, conclusion="success"):
            return {"id": i, "created_at": f"2027-01-{day:02d}T00:00:00Z", "conclusion": conclusion, "html_url": f"run-{i}"}

        def job(i):
            return [{"id": i * 10, "html_url": f"job-{i}"}, {"id": 0, "conclusion": "skipped", "html_url": "no"}]

        data = {"date": "2027-01-09", "merged": 4, "runs": 11,
                "history": {"pr-own-checks.yml": [run(1, 1), run(2, 2)], "pr-checks.yml": [run(3, 3)]},
                "jobs": {"1": job(1), "2": job(2), "3": job(3)},
                "logs": {"10": log(step(ENGINE, row("build.plan", "PASS"), row("build.pr-title", "PASS"))),
                         "20": log(step(ENGINE, row("build.plan", "FAIL"), row("build.a11y", "SKIP"))),
                         "30": log(step(TESTS, "Ran 12 tests in 1.0s"))}}
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "answers.json")
            with open(path, "w") as f:
                json.dump(data, f)
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(proof_page.main(["--offline", path]), 0)
        return out.getvalue()

    def test_page(self):
        page = self.page()
        self.assertIn("| `build.plan` | [FAIL, 2027-01-02](job-2) |", page)
        self.assertIn("| `build.pr-title` | [PASS, 2027-01-01](job-1) |", page)
        self.assertIn("| `build.actions-pinned` | not seen yet |", page)
        self.assertIn("| `build.a11y` | does not fit: ", page)
        self.assertIn("Read on 2027-01-09.", page)
        self.assertIn("| Pull requests merged | 4 |", page)
        self.assertIn("| Tests in one run | [12, 2027-01-03](run-3) |", page)
        self.assertNotIn("{", page)


if __name__ == "__main__":
    unittest.main()
