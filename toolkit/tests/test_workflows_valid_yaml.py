"""Every workflow file must parse as YAML. Miss 2026-12-10 (#132): an unquoted `on: workflow_dispatch` inside a value made
refresh-open-prs.yml invalid; GitHub ran it as a 0-job failure on every push to main and no PR check showed it.
PyYAML ships on GitHub's ubuntu runners; where it is missing the test is skipped locally but fails when CI=true."""
import glob
import os
import unittest

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
FILES = sorted(glob.glob(os.path.join(ROOT, ".github", "workflows", "*.y*ml"))
               + glob.glob(os.path.join(ROOT, "examples", "*", "*-caller.yml")))


class WorkflowsParse(unittest.TestCase):
    def test_pyyaml_available_in_ci(self):
        if yaml is None and os.environ.get("CI"):
            self.fail("PyYAML is missing in CI: the workflow YAML check cannot run")

    def test_files_found(self):
        self.assertTrue(any("refresh-open-prs.yml" in f for f in FILES))

    def test_every_workflow_parses_and_has_name_on_jobs(self):
        if yaml is None:
            self.skipTest("PyYAML not installed")
        for f in FILES:
            with self.subTest(file=os.path.relpath(f, ROOT)):
                with open(f, encoding="utf-8") as fh:
                    doc = yaml.safe_load(fh)
                self.assertIsInstance(doc, dict)
                self.assertIn("name", doc)
                self.assertTrue(True in doc or "on" in doc)  # PyYAML reads the key `on` as boolean True
                self.assertIn("jobs", doc)


if __name__ == "__main__":
    unittest.main()
