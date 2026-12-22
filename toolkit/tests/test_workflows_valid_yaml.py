"""Every workflow file must parse as YAML. Miss 2026-12-10 (#132): an unquoted `on: workflow_dispatch` inside a value made
reusable-refresh-open-prs.yml invalid; GitHub ran it as a 0-job failure on every push to main and no PR check showed it.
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
# every workflow file, including the examples that are not *-caller.yml (merge-request.yml, next-wake-job.yml)
INTERFACE_FILES = sorted(glob.glob(os.path.join(ROOT, ".github", "workflows", "*.y*ml"))
                         + glob.glob(os.path.join(ROOT, "examples", "merge-bot", "*.y*ml")))


def load_no_dupes(fh):
    class Loader(yaml.SafeLoader):
        pass

    def mapping(loader, node):
        keys = [loader.construct_object(k) for k, _ in node.value]
        dupes = {k for k in keys if keys.count(k) > 1}
        if dupes:
            raise yaml.constructor.ConstructorError(None, None, f"duplicate keys {sorted(map(str, dupes))}", node.start_mark)
        return loader.construct_mapping(node)
    Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, mapping)
    return yaml.load(fh, Loader)


class WorkflowsParse(unittest.TestCase):
    def test_pyyaml_available_in_ci(self):
        if yaml is None and os.environ.get("CI"):
            self.fail("PyYAML is missing in CI: the workflow YAML check cannot run")

    def test_duplicate_keys_are_rejected(self):
        if yaml is None:
            self.skipTest("PyYAML not installed")
        with self.assertRaises(yaml.YAMLError):
            load_no_dupes("a: 1\na: 2\n")

    def test_files_found(self):
        self.assertTrue(any("reusable-refresh-open-prs.yml" in f for f in FILES))

    def test_every_workflow_parses_and_has_name_on_jobs(self):
        if yaml is None:
            self.skipTest("PyYAML not installed")
        for f in FILES:
            with self.subTest(file=os.path.relpath(f, ROOT)):
                with open(f, encoding="utf-8") as fh:
                    doc = load_no_dupes(fh)
                self.assertIsInstance(doc, dict)
                self.assertIn("name", doc)
                self.assertTrue(True in doc or "on" in doc)  # PyYAML reads the key `on` as boolean True
                self.assertIn("jobs", doc)
                for jid, job in doc["jobs"].items():  # shape: a job runs steps on a runner or calls a reusable workflow
                    self.assertIsInstance(job, dict, jid)
                    self.assertTrue("runs-on" in job or "uses" in job, f"{jid}: needs runs-on or uses")
                    if "steps" in job:
                        self.assertIsInstance(job["steps"], list, jid)

    def test_no_expression_in_call_interface_descriptions(self):
        """GitHub evaluates `${{ }}` even inside a `description:` of workflow_call/workflow_dispatch inputs, secrets and
        outputs. reusable-next-bot.yml@110e8bf had `secrets.NAME` there and every caller failed at startup with
        "Unrecognized named-value: 'secrets'"."""
        if yaml is None:
            self.skipTest("PyYAML not installed")
        for f in INTERFACE_FILES:
            with self.subTest(file=os.path.relpath(f, ROOT)):
                with open(f, encoding="utf-8") as fh:
                    doc = load_no_dupes(fh)
                triggers = doc.get(True) or doc.get("on") or {}
                if not isinstance(triggers, dict):
                    continue
                for event in ("workflow_call", "workflow_dispatch"):
                    spec = triggers.get(event)
                    if not isinstance(spec, dict):
                        continue
                    for kind in ("inputs", "secrets", "outputs"):
                        for name, item in (spec.get(kind) or {}).items():
                            desc = item.get("description") if isinstance(item, dict) else None
                            if isinstance(desc, str):
                                self.assertNotIn("${{", desc, f"{event}.{kind}.{name}.description")


if __name__ == "__main__":
    unittest.main()
