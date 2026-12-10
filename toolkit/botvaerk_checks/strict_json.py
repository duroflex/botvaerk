"""json.loads that rejects duplicate object keys (a duplicate silently hides the first value)."""
import json


def _pairs(pairs):
    seen = {}
    for k, v in pairs:
        if k in seen:
            raise ValueError(f"duplicate key '{k}'; keep only one")
        seen[k] = v
    return seen


def loads(text):
    return json.loads(text, object_pairs_hook=_pairs)
