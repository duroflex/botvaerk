"""Owner-only waivers: config.json entries or gate:waived[:<id>] labels set by the owner."""


def find(check_id, config, label_events):
    """Return (reason or None, notes). A label by a non-owner actor is ignored and noted."""
    reason = config.waiver(check_id)
    notes = []
    names = {"gate:waived", f"gate:waived:{check_id}"}
    for ev in label_events:
        if ev.get("label") not in names:
            continue
        if config.owner and ev.get("actor") == config.owner:
            reason = reason or f"label {ev['label']} set by owner {config.owner}"
        else:
            notes.append(f"ignored waiver label {ev['label']} by non-owner {ev.get('actor')!r}")
    return reason, notes
