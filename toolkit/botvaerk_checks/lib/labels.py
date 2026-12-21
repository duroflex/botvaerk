"""The allowed-label list (`.botvaerk/labels.json`): parsing, validation and matching. Shared by any.labels-allowed and scripts/labels_prune.py."""
import json

PATH = ".botvaerk/labels.json"


def parse(text):
    """(entries, errors). Entries are dicts with name, reader, prefix; errors are plain sentences (a config error each)."""
    try:
        data = json.loads(text)
    except ValueError as e:
        return [], [f"{PATH} is not valid JSON ({e})"]
    if not isinstance(data, list):
        return [], [f"{PATH} must be a JSON list of {{\"name\", \"reader\", \"prefix\"}} objects"]
    entries, errors = [], []
    for n, e in enumerate(data, 1):
        if not isinstance(e, dict):
            errors.append(f"{PATH} entry {n} is not an object")
            continue
        name, reader, prefix = e.get("name"), e.get("reader"), e.get("prefix", False)
        label = name if isinstance(name, str) and name.strip() else f"entry {n}"
        if not (isinstance(name, str) and name.strip()):
            errors.append(f"{PATH} entry {n} has no name")
        elif not (isinstance(reader, str) and reader.strip()):
            errors.append(f"{PATH}: label {label} has no reader (name the file that reads it)")
        elif not isinstance(prefix, bool):
            errors.append(f"{PATH}: label {label} has a prefix that is not true or false")
        else:
            entries.append({"name": name, "reader": reader, "prefix": prefix})
    return entries, errors


def is_allowed(label, entries):
    return any(label.startswith(e["name"]) if e["prefix"] else label == e["name"] for e in entries)
