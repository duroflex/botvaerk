"""Loader for the always-do step inventory (JSON Lines).

Line 1 is the header ``{"schema":"botvaerk-inventory/1"}``; every following
line is one row object, sorted by ``id`` (ASCII) so new rows are inserted in
place and parallel PRs touch different lines.
"""
import json
import os

SCHEMA = "botvaerk-inventory/1"
DEFAULT_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "inventory.jsonl")


class InventoryError(ValueError):
    pass


def load(path=DEFAULT_PATH):
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    if not lines:
        raise InventoryError("empty inventory")
    try:
        head = json.loads(lines[0])
    except ValueError as e:
        raise InventoryError(f"line 1: {e}") from None
    if head != {"schema": SCHEMA}:
        raise InventoryError(f"line 1: header must be {{\"schema\":\"{SCHEMA}\"}}")
    rows = []
    for n, line in enumerate(lines[1:], start=2):
        try:
            row = json.loads(line)
        except ValueError as e:
            raise InventoryError(f"line {n}: {e}") from None
        if not isinstance(row, dict) or "id" not in row:
            raise InventoryError(f"line {n}: must be one object with an id")
        rows.append(row)
    ids = [r["id"] for r in rows]
    if len(ids) != len(set(ids)):
        dup = sorted({i for i in ids if ids.count(i) > 1})
        raise InventoryError(f"duplicate ids: {dup}")
    if ids != sorted(ids):
        raise InventoryError("rows must be sorted by id (ASCII)")
    return rows
