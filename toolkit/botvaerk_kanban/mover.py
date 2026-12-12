"""Which Project Status column a card belongs in. Pure.

Closed -> Done. Otherwise the furthest `stage:*` label decides (metrics.current_stage, the same rule as
metrics and alerts); no stage label -> New. Label names are compared in lower case.
"""
from .metrics import STAGES, STAGE_PREFIX, current_stage

DONE = "Done"
NEW = "New"
COLUMNS = tuple(s.capitalize() for s in STAGES) + (DONE,)


def label_names(labels):
    return [((x.get("name") if isinstance(x, dict) else x) or "").lower() for x in labels or []]


def column_for(labels, state="open"):
    """`labels`: names or API label objects. `state`: `open` or `closed`. Returns one of COLUMNS."""
    if str(state).lower() == "closed":
        return DONE
    names = label_names(labels)
    stage = current_stage(n[len(STAGE_PREFIX):] for n in names if n.startswith(STAGE_PREFIX))
    return stage.capitalize() if stage else NEW
