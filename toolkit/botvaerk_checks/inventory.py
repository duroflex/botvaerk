"""Loader for the always-do step inventory: one JSON file per row.

``data/inventory.d/<id>.json`` holds one row object whose ``id`` equals the file name (without
``.json``). A new check adds a new file, so parallel PRs never edit the same file. The schema
marker lives here, not in the files.
"""
import json
import os

SCHEMA = "botvaerk-inventory/1"
DEFAULT_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "inventory.d")


class InventoryError(ValueError):
    pass


def load(path=DEFAULT_PATH):
    """Return the rows of every ``*.json`` file in the directory, sorted by id (ASCII)."""
    if not os.path.isdir(path):
        raise InventoryError(f"inventory directory not found: {path}")
    rows = []
    for name in sorted(os.listdir(path)):
        if name.startswith("."):
            continue
        if not name.endswith(".json"):
            raise InventoryError(f"{name}: only <id>.json files are allowed")
        try:
            with open(os.path.join(path, name), encoding="utf-8") as f:
                row = json.load(f)
        except ValueError as e:
            raise InventoryError(f"{name}: {e}") from None
        if not isinstance(row, dict) or "id" not in row:
            raise InventoryError(f"{name}: must be one object with an id")
        if row["id"] + ".json" != name:
            raise InventoryError(f"{name}: id {row['id']!r} must match the file name")
        rows.append(row)
    return sorted(rows, key=lambda r: r["id"])
