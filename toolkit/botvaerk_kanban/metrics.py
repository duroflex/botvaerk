"""Flow metrics of one issue from its timeline events. Pure; `fetch_events` is the only network code.

An event is a dict with `event` (labeled, unlabeled, closed, reopened), `at` (ISO time) and, for label
events, `label` (name). Other events are ignored. Time while the issue is closed counts for nothing: not in stage or blocked time, not in lead time, not in ages.
"""
from datetime import datetime, timezone

STAGES = ("new", "ready", "build", "validate", "deliver", "operate")
STAGE_PREFIX = "stage:"
BLOCKED = "blocked"


def parse_time(stamp):
    t = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def normalize(timeline):
    """GitHub timeline items -> events of this module (`created_at` -> `at`, `label.name` -> `label`)."""
    out = []
    for item in timeline:
        kind = item.get("event")
        at = item.get("at") or item.get("created_at")
        if kind not in ("labeled", "unlabeled", "closed", "reopened") or not at:
            continue
        label = item.get("label")
        label = label.get("name") if isinstance(label, dict) else label
        out.append({"event": kind, "at": at, "label": label.lower() if isinstance(label, str) else label})
    return out


def fetch_events(api, issue):
    """Read the timeline of an issue. `api`: a Forge, or the client of one (get, paged, repo)."""
    from botvaerk_forge import as_forge   # lazy: the rest of this module is pure
    return normalize(as_forge(api).issue_timeline(issue))


def current_stage(stages):
    """The ONE rule for the current stage, used by metrics, alerts and the mover: of the stage names present
    (without the `stage:` prefix), the furthest one in STAGES wins. Unknown names are ignored; none -> None."""
    known = [STAGES.index(s) for s in stages if s in STAGES]
    return STAGES[max(known)] if known else None


def compute(events, now=None):
    """Return a dict:
    stage_seconds  seconds per stage (all six keys), while open
    lead_seconds   first stage label to closed, minus the time spent closed in between; None if never staged
                   or not closed at the end
    blocked_seconds  total time with the `blocked` label while open
    stage, stage_since  current stage (furthest stage label wins, see `current_stage`) and when that label was
                   last (re)applied (None when closed or no stage)
    blocked_since  start of the current blocked interval (None when not blocked or closed)
    stage_age, blocked_age  open seconds since stage_since / blocked_since (closed time not counted);
                   None when there is no such stage/interval or the issue is closed
    `now` (datetime) lets open intervals count up to now; without it they stop at the last event.
    Label names are compared in lower case.
    """
    evs = sorted(({**e, "t": parse_time(e["at"])} for e in events), key=lambda e: e["t"])
    stage_seconds = {s: 0.0 for s in STAGES}
    blocked_seconds = 0.0
    open_clock = 0.0     # seconds the issue has been open so far
    active = {}          # stage -> (time its label was last applied, open_clock then)
    blocked_at = None    # (time, open_clock) of the current blocked label
    closed_at = None
    first_stage = None   # open_clock when the first stage label was applied
    lead = None
    last_t = None

    def current():
        return current_stage(active)

    def advance(t):
        nonlocal blocked_seconds, last_t, open_clock
        if last_t is not None and closed_at is None and t > last_t:
            secs = (t - last_t).total_seconds()
            open_clock += secs
            if current():
                stage_seconds[current()] += secs
            if blocked_at is not None:
                blocked_seconds += secs
        last_t = t

    for e in evs:
        advance(e["t"])
        kind, label = e["event"], (e.get("label") or "").lower()
        if kind == "labeled" and label.startswith(STAGE_PREFIX) and label[len(STAGE_PREFIX):] in STAGES:
            active[label[len(STAGE_PREFIX):]] = (e["t"], open_clock)
            if first_stage is None:
                first_stage = open_clock
        elif kind == "unlabeled" and label.startswith(STAGE_PREFIX):
            active.pop(label[len(STAGE_PREFIX):], None)
        elif kind == "labeled" and label == BLOCKED:
            blocked_at = (e["t"], open_clock)
        elif kind == "unlabeled" and label == BLOCKED:
            blocked_at = None
        elif kind == "closed" and closed_at is None:
            closed_at = e["t"]
            if first_stage is not None:
                lead = open_clock - first_stage
        elif kind == "reopened" and closed_at is not None:
            closed_at = None
            last_t = e["t"]
    if now is not None:
        advance(now if now.tzinfo else now.replace(tzinfo=timezone.utc))
    if closed_at is not None:
        stage = stage_since = blocked_since = stage_age = blocked_age = None
    else:
        lead = None
        stage = current()
        stage_since = active[stage][0] if stage else None
        stage_age = open_clock - active[stage][1] if stage else None
        blocked_since = blocked_at[0] if blocked_at else None
        blocked_age = open_clock - blocked_at[1] if blocked_at else None
    return {"stage_seconds": stage_seconds, "lead_seconds": lead, "blocked_seconds": blocked_seconds,
            "stage": stage, "stage_since": stage_since, "blocked_since": blocked_since,
            "stage_age": stage_age, "blocked_age": blocked_age}


def fmt_duration(seconds):
    """Plain words for a duration: `2d 3h`, `5h 10m`, `12m`. Negative values show as `0m`."""
    m = max(0, int(seconds // 60))
    d, rest = divmod(m, 1440)
    h, mins = divmod(rest, 60)
    if d:
        return f"{d}d {h}h"
    return f"{h}h {mins}m" if h else f"{mins}m"


def report(result):
    """Short text of `compute` output."""
    lines = ["Stage time:"]
    lines += [f"- {s}: {fmt_duration(result['stage_seconds'][s])}" for s in STAGES]
    lead = result["lead_seconds"]
    lines.append("Lead time: " + (fmt_duration(lead) if lead is not None else "not closed yet"))
    lines.append("Blocked time: " + fmt_duration(result["blocked_seconds"]))
    return "\n".join(lines)
