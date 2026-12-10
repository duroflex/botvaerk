import os
import re
import tempfile
import unittest

from botvaerk_checks import inventory, runner

STAGES = {"new", "ready", "build", "validate", "deliver", "operate", "any", "weekly"}
KINDS = {"D", "J", "external"}
KEYS = {"id", "stage", "kind", "check", "stamp", "planned", "step"}
ID_RE = re.compile(r"^[a-z]+\.[a-z0-9]+(-[a-z0-9]+)*$")


def registered():
    return {c.id for c in runner.discover(project_dir="/nonexistent")}


class InventoryTest(unittest.TestCase):
    def setUp(self):
        self.steps = inventory.load()

    def test_keys(self):
        for s in self.steps:
            self.assertEqual(set(s), KEYS, s.get("id"))
            self.assertIn(s["stage"], STAGES, s["id"])
            self.assertIn(s["kind"], KINDS, s["id"])
            self.assertIsInstance(s["planned"], bool, s["id"])
            self.assertTrue(s["step"], s["id"])
            for k in ("check", "stamp"):
                self.assertTrue(s[k] is None or isinstance(s[k], str), s["id"])

    def test_ids(self):
        ids = [s["id"] for s in self.steps]
        self.assertEqual(len(ids), len(set(ids)))
        for s in self.steps:
            self.assertRegex(s["id"], ID_RE)
            self.assertEqual(s["id"].split(".")[0], s["stage"], s["id"])

    def test_rows_sorted_by_id(self):
        ids = [s["id"] for s in self.steps]
        self.assertEqual(ids, sorted(ids))

    def test_file_format(self):
        with open(inventory.DEFAULT_PATH, encoding="utf-8") as f:
            lines = f.read().splitlines()
        self.assertEqual(lines[0], '{"schema":"botvaerk-inventory/1"}')
        self.assertEqual(len(lines), len(self.steps) + 1)
        for line in lines[1:]:
            self.assertFalse(line.endswith(","), line)

    def test_load_rejects_bad_files(self):
        head = '{"schema":"botvaerk-inventory/1"}\n'
        row = '{"id": "%s"}\n'
        cases = {
            "bad schema": '{"schema":"x"}\n',
            "unsorted": head + row % "b.x" + row % "a.x",
            "duplicate": head + row % "a.x" + row % "a.x",
            "trailing comma": head + '{"id": "a.x"},\n',
            "not object": head + "[1]\n",
        }
        for name, text in cases.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as d:
                p = os.path.join(d, "i.jsonl")
                with open(p, "w", encoding="utf-8") as f:
                    f.write(text)
                with self.assertRaises(inventory.InventoryError):
                    inventory.load(p)

    def test_kind_rules(self):
        for s in self.steps:
            if s["kind"] == "D":
                self.assertTrue(s["check"], s["id"])
            if s["kind"] == "J":
                self.assertIsNone(s["check"], s["id"])
                self.assertTrue(s["stamp"], s["id"])
            if s["kind"] == "external":
                self.assertIsNone(s["check"], s["id"])

    def test_not_planned_is_registered(self):
        reg = registered()
        for s in self.steps:
            if not s["planned"]:
                self.assertIn(s["check"], reg, s["id"])

    def test_registered_is_not_planned(self):
        reg = registered()
        for s in self.steps:
            if s["planned"] and s["check"] in reg:
                self.fail(f"{s['id']}: check {s['check']} is registered, mark planned=false")

    def test_every_registered_check_has_a_row(self):
        covered = {s["check"] for s in self.steps if s["check"]}
        missing = registered() - covered
        self.assertFalse(missing, f"registered checks without an inventory row: {sorted(missing)}")


if __name__ == "__main__":
    unittest.main()
