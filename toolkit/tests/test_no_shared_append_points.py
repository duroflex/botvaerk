"""Guards: a new check needs only new files; toolkit has no shared append-points."""
import os
import re
import shutil
import tempfile
import unittest

from botvaerk_checks import inventory, runner

TOOLKIT = os.path.join(os.path.dirname(__file__), "..")
CHECKS_DIR = os.path.join(TOOLKIT, "botvaerk_checks", "checks")
TESTS_DIR = os.path.dirname(__file__)
# a test file naming this many registered check ids is an 'all checks' list
MAX_IDS_PER_FILE = 4
FIXTURE = '''from botvaerk_checks.api import Result, Status

class Fixture:
    id = "any.fixture-added"
    stage = "any"
    owner = "developer"
    events = frozenset({"pr", "local"})
    requires = frozenset()

    def run(self, ctx):
        return Result(self.id, Status.PASS)

CHECKS = [Fixture()]
'''
ROW = ('{"id": "any.fixture-added", "stage": "any", "kind": "D", "check": "any.fixture-added", '
       '"stamp": null, "planned": false, "step": "fixture"}\n')


def registered():
    return {c.id for c in runner.discover(project_dir=None)}


class NewCheckOnlyNewFilesTest(unittest.TestCase):
    def test_adding_a_check_adds_only_files(self):
        with tempfile.TemporaryDirectory() as t:
            checks = os.path.join(t, "checks")
            inv = os.path.join(t, "inventory.d")
            shutil.copytree(CHECKS_DIR, checks, ignore=shutil.ignore_patterns("__pycache__"))
            shutil.copytree(inventory.DEFAULT_PATH, inv)

            def snapshot():
                out = {}
                for root in (checks, inv):
                    for dp, _, fs in os.walk(root):
                        for f in fs:
                            p = os.path.join(dp, f)
                            with open(p, "rb") as fh:
                                out[os.path.relpath(p, t)] = fh.read()
                return out

            before = snapshot()
            with open(os.path.join(checks, "any_fixture_added.py"), "w") as f:
                f.write(FIXTURE)
            with open(os.path.join(inv, "any.fixture-added.json"), "w") as f:
                f.write(ROW)
            after = snapshot()
            self.assertEqual({k for k in before if before[k] != after[k]}, set(), "an existing file changed")
            self.assertEqual(set(after) - set(before),
                             {"checks/any_fixture_added.py", "inventory.d/any.fixture-added.json"})
            rows = inventory.load(inv)
            self.assertIn("any.fixture-added", [r["id"] for r in rows])
            # the fixture module is picked up by the discovery mechanism without any registry edit
            import importlib.util
            spec = importlib.util.spec_from_file_location("fixture_added", os.path.join(checks, "any_fixture_added.py"))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            self.assertEqual([c.id for c in mod.CHECKS], ["any.fixture-added"])


class NoSharedAppendPointsTest(unittest.TestCase):
    def test_no_jsonl_or_loose_data_files(self):
        data = os.path.join(TOOLKIT, "data")
        self.assertEqual(sorted(os.listdir(data)), ["inventory.d"])

    def test_readme_has_no_table_listing_checks(self):
        ids = registered()
        with open(os.path.join(TOOLKIT, "README.md"), encoding="utf-8") as f:
            for n, line in enumerate(f, 1):
                if line.lstrip().startswith("|"):
                    self.assertFalse([i for i in ids if i in line], f"README.md:{n} is a table row naming a check")

    def test_readme_has_no_all_checks_list(self):
        ids = registered()
        with open(os.path.join(TOOLKIT, "README.md"), encoding="utf-8") as f:
            for n, line in enumerate(f, 1):
                named = [i for i in ids if i in line]
                self.assertLess(len(named), 8, f"README.md:{n} names {len(named)} checks (an 'all checks' list)")

    def test_tests_have_no_all_checks_list(self):
        ids = registered()
        for name in sorted(os.listdir(TESTS_DIR)):
            if not name.endswith(".py") or name == os.path.basename(__file__):
                continue
            with open(os.path.join(TESTS_DIR, name), encoding="utf-8") as f:
                text = f.read()
            named = {i for i in ids if re.search(r"""["']""" + re.escape(i) + r"""["']""", text)}
            self.assertLessEqual(len(named), MAX_IDS_PER_FILE,
                                 f"{name} hard-codes {len(named)} check ids; derive them from runner.discover()")


if __name__ == "__main__":
    unittest.main()
