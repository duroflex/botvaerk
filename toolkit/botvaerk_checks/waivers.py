"""Owner-only waivers: config.json entries or gate:waived[:<id>] labels set by the owner."""


def _same(a, b):
    return isinstance(a, str) and isinstance(b, str) and a.casefold() == b.casefold()


def find(check_id, config, label_events, labels):
    """Return (reason or None, notes).

    label_events are chronological; per label only the LAST event counts, and only
    if it is "labeled" and the label is still in `labels`. A label by a non-owner
    actor is ignored and noted. A config waiver with an empty reason is ignored and noted.
    """
    notes = []
    reason = config.waiver(check_id)
    if reason is not None and not str(reason).strip():
        notes.append("waiver ignored: empty reason")
        reason = None
    names = {"gate:waived", f"gate:waived:{check_id}"}
    last = {}
    for ev in label_events:
        if ev.get("label") in names:
            last[ev["label"]] = ev
    for label, ev in last.items():
        if ev.get("action", "labeled") != "labeled" or label not in labels:
            continue
        if config.owner and _same(ev.get("actor"), config.owner):
            reason = reason or f"label {label} set by owner {config.owner}"
        else:
            notes.append(f"ignored waiver label {label} by non-owner {ev.get('actor')!r}")
    return reason, notes
