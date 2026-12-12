"""Event-driven alerts: an issue blocked too long, or sitting too long in a stage. Pure.

Hours, not dates: nothing here is a deadline. A limit is exceeded only when the age is strictly greater than it.
Ages count open time only (closed time is skipped), so there is no false alert right after a reopen. A stage with no entry in `stage_hours` is never flagged.
"""
from . import metrics

MARKER = "<!-- botvaerk-kanban-alert -->"
DEFAULT_BLOCKED_HOURS = 72
DEFAULT_STAGE_HOURS = {"ready": 168, "build": 168, "validate": 72, "deliver": 72}


def find(events, now, blocked_hours=DEFAULT_BLOCKED_HOURS, stage_hours=None):
    """List of plain sentences, empty when all is fine. `now` is a datetime; None thresholds switch a rule off."""
    stage_hours = DEFAULT_STAGE_HOURS if stage_hours is None else stage_hours
    r = metrics.compute(events, now)
    out = []
    if r["blocked_age"] is not None and blocked_hours is not None:
        age = r["blocked_age"]
        if age > blocked_hours * 3600:
            out.append(f"Blocked for {metrics.fmt_duration(age)} (limit {blocked_hours}h). "
                       "Say what is missing, or remove the `blocked` label.")
    limit = stage_hours.get(r["stage"]) if r["stage"] else None
    if limit is not None and r["stage_age"] is not None:
        age = r["stage_age"]
        if age > limit * 3600:
            out.append(f"In stage {r['stage']} for {metrics.fmt_duration(age)} (limit {limit}h). "
                       "Move it on, split it, or say why it waits.")
    return out


def comment(findings):
    """Comment text (with a marker so a bot can edit it in place); empty string when nothing to say."""
    if not findings:
        return ""
    return MARKER + "\n**Flow alert**\n" + "\n".join(f"- {f}" for f in findings)
