import json
import os
import re
import unittest

from botvaerk_checks import runner

PATH = os.path.join(os.path.dirname(__file__), "..", "data", "inventory.json")
STAGES = {"new", "ready", "build", "validate", "deliver", "operate", "any", "weekly"}
KINDS = {"D", "J", "external"}
KEYS = {"id", "stage", "kind", "check", "stamp", "planned", "step"}
ID_RE = re.compile(r"^[a-z]+\.[a-z0-9]+(-[a-z0-9]+)*$")


def load():
    with open(PATH, encoding="utf-8") as f:
        text = f.read()
    return text, json.loads(text)


def registered():
    return {c.id for c in runner.discover(project_dir="/nonexistent")}


class InventoryTest(unittest.TestCase):
    def setUp(self):
        self.text, self.doc = load()
        self.steps = self.doc["steps"]

    def test_schema_and_keys(self):
        self.assertEqual(self.doc["schema"], "botvaerk-inventory/1")
        self.assertEqual(set(self.doc), {"schema", "steps"})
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

    def test_one_line_per_step(self):
        lines = self.text.splitlines()
        self.assertEqual(len(lines), len(self.steps) + 2)
        self.assertEqual(lines[0], '{"schema":"botvaerk-inventory/1","steps":[')
        self.assertEqual(lines[-1], "]}")
        body = lines[1:-1]
        for i, line in enumerate(body):
            want = line[:-1] if i < len(body) - 1 else line
            if i < len(body) - 1:
                self.assertTrue(line.endswith(","), line)
            self.assertIsInstance(json.loads(want), dict)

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


if __name__ == "__main__":
    unittest.main()
