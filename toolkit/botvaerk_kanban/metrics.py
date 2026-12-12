"""Flow metrics of one issue from its timeline events. Pure; `fetch_events` is the only network code.

An event is a dict with `event` (labeled, unlabeled, closed, reopened), `at` (ISO time) and, for label
events, `label` (name). Other events are ignored. Time while the issue is closed counts for nothing.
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
        out.append({"event": kind, "at": at, "label": label})
    return out


def fetch_events(api, issue):
    """Read the timeline of an issue through REST. `api` has `paged(path)` (botvaerk_gate.gh_rest.GhApi)."""
    return normalize(api.paged(f"repos/{{repo}}/issues/{int(issue)}/timeline"))


def compute(events, now=None):
    """Return a dict:
    stage_seconds  seconds per stage (all six keys), while open
    lead_seconds   first stage label to closed; None if never staged or not closed at the end
    blocked_seconds  total time with the `blocked` label while open
    stage, stage_since     current stage and when it began (None when closed or no stage)
    blocked_since  start of the current blocked interval (None when not blocked or closed)
    `now` (datetime) lets open intervals count up to now; without it they stop at the last event.
    """
    evs = sorted(({**e, "t": parse_time(e["at"])} for e in events), key=lambda e: e["t"])
    stage_seconds = {s: 0.0 for s in STAGES}
    blocked_seconds = 0.0
    active = {}          # stage -> time its label was added; the newest one is the current stage
    blocked_at = None    # start of the current blocked label
    closed_at = None
    first_stage = None
    last_t = None
    stage_since = blocked_since = None

    def current():
        return max(active, key=active.get) if active else None

    def advance(t):
        nonlocal blocked_seconds, last_t
        if last_t is not None and closed_at is None and t > last_t:
            secs = (t - last_t).total_seconds()
            if current():
                stage_seconds[current()] += secs
            if blocked_at is not None:
                blocked_seconds += secs
        last_t = t

    for e in evs:
        advance(e["t"])
        kind, label = e["event"], e.get("label") or ""
        if kind == "labeled" and label.startswith(STAGE_PREFIX) and label[len(STAGE_PREFIX):] in STAGES:
            active[label[len(STAGE_PREFIX):]] = e["t"]
            first_stage = first_stage or e["t"]
        elif kind == "unlabeled" and label.startswith(STAGE_PREFIX):
            active.pop(label[len(STAGE_PREFIX):], None)
        elif kind == "labeled" and label == BLOCKED:
            blocked_at = e["t"]
        elif kind == "unlabeled" and label == BLOCKED:
            blocked_at = None
        elif kind == "closed" and closed_at is None:
            closed_at = e["t"]
        elif kind == "reopened" and closed_at is not None:
            closed_at = None
            last_t = e["t"]
    if now is not None:
        advance(now if now.tzinfo else now.replace(tzinfo=timezone.utc))
    if closed_at is None:
        if current():
            stage_since = active[current()]
        blocked_since = blocked_at
    lead = None
    if first_stage and closed_at and closed_at >= first_stage:
        lead = (closed_at - first_stage).total_seconds()
    return {"stage_seconds": stage_seconds, "lead_seconds": lead, "blocked_seconds": blocked_seconds,
            "stage": current() if closed_at is None else None, "stage_since": stage_since,
            "blocked_since": blocked_since}


def fmt_duration(seconds):
    """Plain words for a duration: `2d 3h`, `5h 10m`, `12m`."""
    m = int(seconds // 60)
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
