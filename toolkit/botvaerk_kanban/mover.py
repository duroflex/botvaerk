"""Which Project Status column a card belongs in. Pure.

Closed -> Done. Otherwise the furthest `stage:*` label decides; no stage label -> New.
"""
from .metrics import STAGES, STAGE_PREFIX

DONE = "Done"
NEW = "New"
COLUMNS = tuple(s.capitalize() for s in STAGES) + (DONE,)


def label_names(labels):
    return [(x.get("name") if isinstance(x, dict) else x) or "" for x in labels or []]


def column_for(labels, state="open"):
    """`labels`: names or API label objects. `state`: `open` or `closed`. Returns one of COLUMNS."""
    if str(state).lower() == "closed":
        return DONE
    found = [STAGES.index(n[len(STAGE_PREFIX):]) for n in label_names(labels)
             if n.startswith(STAGE_PREFIX) and n[len(STAGE_PREFIX):] in STAGES]
    return STAGES[max(found)].capitalize() if found else NEW
