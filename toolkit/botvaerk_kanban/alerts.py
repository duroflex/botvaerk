"""Event-driven alerts: an issue blocked too long, or sitting too long in a stage. Pure.

Hours, not dates: nothing here is a deadline. A stage with no entry in `stage_hours` is never flagged.
"""
from . import metrics

MARKER = "<!-- botvaerk-kanban-alert -->"
DEFAULT_BLOCKED_HOURS = 72
DEFAULT_STAGE_HOURS = {"ready": 168, "build": 168, "validate": 72, "deliver": 72}


def find(events, now, blocked_hours=DEFAULT_BLOCKED_HOURS, stage_hours=None):
    """List of plain sentences, empty when all is fine. `now` is a datetime; None thresholds switch a rule off."""
    stage_hours = DEFAULT_STAGE_HOURS if stage_hours is None else stage_hours
    r = metrics.compute(events)
    out = []
    if r["blocked_since"] and blocked_hours is not None:
        age = (now - r["blocked_since"]).total_seconds()
        if age > blocked_hours * 3600:
            out.append(f"Blocked for {metrics.fmt_duration(age)} (limit {blocked_hours}h). "
                       "Say what is missing, or remove the `blocked` label.")
    limit = stage_hours.get(r["stage"]) if r["stage"] else None
    if limit is not None and r["stage_since"]:
        age = (now - r["stage_since"]).total_seconds()
        if age > limit * 3600:
            out.append(f"In stage {r['stage']} for {metrics.fmt_duration(age)} (limit {limit}h). "
                       "Move it on, split it, or say why it waits.")
    return out


def comment(findings):
    """Comment text (with a marker so a bot can edit it in place); empty string when nothing to say."""
    if not findings:
        return ""
    return MARKER + "\n**Flow alert**\n" + "\n".join(f"- {f}" for f in findings)
