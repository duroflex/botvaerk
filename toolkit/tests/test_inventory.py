import json
import os
import re
import tempfile
import unittest

from botvaerk_checks import inventory, runner

STAGES = {"new", "ready", "build", "validate", "deliver", "operate", "any", "weekly", "monthly"}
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

    def test_one_file_per_row(self):
        names = sorted(os.listdir(inventory.DEFAULT_PATH))
        self.assertEqual(sorted(names), sorted(s["id"] + ".json" for s in self.steps))
        self.assertFalse(os.path.exists(os.path.join(inventory.DEFAULT_PATH, "..", "inventory.jsonl")))
        for n in names:
            with open(os.path.join(inventory.DEFAULT_PATH, n), encoding="utf-8") as f:
                self.assertNotIn("schema", json.load(f), n)

    def test_load_returns_rows_sorted_by_id(self):
        ids = [s["id"] for s in self.steps]
        self.assertEqual(ids, sorted(ids))

    def test_load_rejects_bad_dirs(self):
        row = '{"id": "a.x"}'
        cases = {
            "id/name mismatch": {"b.x.json": row},
            "not json": {"a.x.json": "{nope"},
            "not object": {"a.x.json": "[1]"},
            "no id": {"a.x.json": "{}"},
            "stray file": {"a.x.json": row, "notes.txt": "x"},
        }
        for name, files in cases.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as d:
                for fn, text in files.items():
                    with open(os.path.join(d, fn), "w", encoding="utf-8") as f:
                        f.write(text)
                with self.assertRaises(inventory.InventoryError):
                    inventory.load(d)
        with self.assertRaises(inventory.InventoryError):
            inventory.load("/nonexistent/inventory.d")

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
            if not s["planned"] and s["kind"] == "D":  # J and external steps have no engine check; planned false means shipped (e.g. a workflow)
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
