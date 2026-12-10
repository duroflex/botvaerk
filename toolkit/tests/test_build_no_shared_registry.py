import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_no_shared_registry import NoSharedRegistry
from botvaerk_checks.context.fixture import FixtureContext


def run(changed, params=None):
    d = {"changed_files": changed, "config": {"owner": "dad"}}
    if params is not None:
        d["config"]["params"] = {"build.no-shared-registry": params}
    return NoSharedRegistry().run(FixtureContext(d))


class NoSharedRegistryTest(unittest.TestCase):
    def test_default_passes_everything(self):
        self.assertEqual(run(["a/registry.json"]).status, Status.PASS)

    def test_pass_other_file(self):
        self.assertEqual(run(["src/new.py"], {"shared_registries": ["a/registry.json"]}).status, Status.PASS)

    def test_fail_listed_file(self):
        r = run(["src/new.py", "a/registry.json"], {"shared_registries": ["a/registry.json"]})
        self.assertEqual(r.status, Status.FAIL)
        self.assertEqual(len(r.findings), 1)
        self.assertIn("a/registry.json", r.findings[0])

    def test_fail_glob(self):
        self.assertEqual(run(["x/all.md"], {"shared_registries": ["x/*.md"]}).status, Status.FAIL)

    def test_bad_param_fails(self):
        self.assertEqual(run(["a"], {"shared_registries": "a"}).status, Status.FAIL)

    def test_cli_exit_code_1(self):
        import json, os, tempfile
        from .helpers import cli
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "f.json")
            with open(p, "w") as f:
                json.dump({"changed_files": ["a/registry.json"],
                           "config": {"owner": "dad", "params": {"build.no-shared-registry": {"shared_registries": ["a/registry.json"]}}}}, f)
            rc, _ = cli("--project-checks", os.path.join(d, "none"), "run", "--event", "local",
                        "--only", "build.no-shared-registry", "--fixture", p)
        self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
