"""Flow metrics and flow-policy findings from issues, their label events and comments. Pure functions, stdlib only.

The policy lives in `plugins/botvaerk/skills/flow/references/flow-policies.md`. An item is a plain dict:
{number, title, state, state_reason, labels, created_at, closed_at, assignees, texts, events}, where `events` is a
chronological list of {label, action ("labeled" | "unlabeled"), at}. `fetch()` builds the items from the GitHub REST API
(the caller passes the HTTP functions, so tests and both callers share one code path). No forecasting.
"""
import datetime
import math
import re

CLASSES = ("expedite", "fixed-date", "standard", "intangible")
REASONS = ("waiting-on-owner", "ci-queue", "conflict", "other-thread", "external")
STAGES = ("new", "ready", "build", "validate", "deliver", "operate")
IN_FLIGHT = ("build", "validate")
DEFAULTS = {
    "wip_cap": 3, "runner_queue_limit": 2, "window_days": 28, "min_samples": 10, "little_tolerance": 1.5,
    "target_age": {"expedite": 1, "fixed-date": 7, "standard": 14, "intangible": 30},
}
PARKED = re.compile(r"^\s*Parked:\s*\S", re.M)
UNBLOCK = re.compile(r"^\s*Unblock owner:\s*@?\w", re.M)
DUE = re.compile(r"^due:(\d{4}-\d{2}-\d{2})$")
FETCH_DAYS = 90  # closed issues older than this are not read
LITTLE_MIN_DONE = 3


def ts(s):
    return datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))


def days(delta):
    return delta.total_seconds() / 86400


def percentile(values, p):
    """Nearest rank: the smallest value with at least p percent of the values at or below it. None for no values."""
    if not values:
        return None
    v = sorted(values)
    return v[max(0, math.ceil(p / 100 * len(v)) - 1)]


def policy_from_profile(profile):
    """Defaults, overridden by `- <name>: <number>` bullets of the profile section 'Flow policy'.
    Names: WIP cap, Runner queue limit, Window days, Min samples, Little tolerance, Target age <class> (days)."""
    p = {**DEFAULTS, "target_age": dict(DEFAULTS["target_age"])}
    for b in profile.bullets("Flow policy"):
        m = re.fullmatch(r"([A-Za-z ]+?):\s*(\d+(?:\.\d+)?)(?:\s*days?)?", b)
        if not m:
            continue
        name, num = m.group(1).strip().lower(), float(m.group(2))
        if name.startswith("target age "):
            if name[11:] in CLASSES:
                p["target_age"][name[11:]] = num
        elif name.replace(" ", "_") in DEFAULTS and name.replace(" ", "_") != "target_age":
            p[name.replace(" ", "_")] = num if name == "little tolerance" else int(num)
    return p


def stage(item):
    known = [lb[6:] for lb in item["labels"] if lb.startswith("stage:") and lb[6:] in STAGES]
    return max(known, key=STAGES.index) if known else None


def item_class(item):
    found = [lb[6:] for lb in item["labels"] if lb.startswith("class:") and lb[6:] in CLASSES]
    return found[0] if len(found) == 1 else None


def label_spans(item, pred, now):
    """[(label, start, end)] for every label with pred(name), replayed from the events. A label that is on
    without an event (offline data) counts from creation. Open spans end at `now`."""
    spans, on = [], {}
    for e in item["events"]:
        n = e["label"]
        if not pred(n):
            continue
        if e["action"] == "labeled" and n not in on:
            on[n] = ts(e["at"])
        elif e["action"] == "unlabeled" and n in on:
            spans.append((n, on.pop(n), ts(e["at"])))
    for n in item["labels"]:
        if pred(n) and n not in on:
            on[n] = ts(item["created_at"])
    return spans + [(n, s, now) for n, s in on.items()]


def is_blocked_label(name):
    return name == "blocked" or name.startswith("blocked:")


def blocked_spans(item, now):
    """[(reason, start, end)]; reason is None for a plain `blocked` label or one outside the taxonomy."""
    out = []
    for n, s, e in label_spans(item, is_blocked_label, now):
        r = n[8:] if n.startswith("blocked:") else None
        out.append((r if r in REASONS else None, s, e))
    return out


def started_at(item):
    firsts = [ts(e["at"]) for e in item["events"] if e["label"] == "stage:build" and e["action"] == "labeled"]
    return min(firsts) if firsts else ts(item["created_at"])


def overlap(span, lo, hi):
    return max(0.0, days(min(span[2], hi) - max(span[1], lo)))


def completed(item):
    return item["state"] == "closed" and item.get("state_reason") not in ("not_planned", "duplicate") and bool(item.get("closed_at"))


def cycle_days(item, now):
    return days(ts(item["closed_at"]) - started_at(item)) if completed(item) else None


def parked(item):
    return "parked" in item["labels"]


def threshold(cls, done_by_class, done_all, policy):
    """(days, source): the item class's 85th percentile of completed cycle time, else the overall one, else the default.
    Each needs at least `min_samples` completed items."""
    n = policy["min_samples"]
    if len(done_by_class.get(cls, [])) >= n:
        return percentile(done_by_class[cls], 85), "p85 of the class"
    if len(done_all) >= n:
        return percentile(done_all, 85), "p85 of all"
    return policy["target_age"].get(cls, policy["target_age"]["standard"]), "default"


def metrics(items, now, policy, runner_queue=None):
    win = policy["window_days"]
    lo = now - datetime.timedelta(days=win)
    done = [i for i in items if completed(i)]
    cyc = {i["number"]: cycle_days(i, now) for i in done}
    done_by_class, in_win = {}, [i for i in done if ts(i["closed_at"]) >= lo]
    for i in done:
        done_by_class.setdefault(item_class(i) or "none", []).append(cyc[i["number"]])
    all_cyc = list(cyc.values())
    win_cyc = [cyc[i["number"]] for i in in_win]
    open_items = [i for i in items if i["state"] == "open"]
    live = [i for i in open_items if not parked(i)]
    build = [i for i in live if stage(i) == "build"]
    in_flight = [i for i in live if stage(i) in IN_FLIGHT]
    blocked_by_reason, total_blocked_win = {}, 0.0
    for i in items:
        for r, s, e in blocked_spans(i, now):
            d = overlap((r, s, e), lo, now)
            if d:
                blocked_by_reason[r or "no reason"] = blocked_by_reason.get(r or "no reason", 0.0) + d
    for i in in_win:
        total_blocked_win += sum(overlap(sp, started_at(i), ts(i["closed_at"])) for sp in blocked_spans(i, now))
    waiting = [i for i in open_items if any(r == "waiting-on-owner" for r, _, _ in blocked_spans(i, now))]
    oldest = max((days(now - min(s for r, s, e in blocked_spans(i, now) if r == "waiting-on-owner")) for i in waiting), default=None)
    queue_high = runner_queue is not None and runner_queue > policy["runner_queue_limit"]
    cap = max(1, policy["wip_cap"] - 1) if queue_high else policy["wip_cap"]
    expedite_in_build = any(item_class(i) == "expedite" for i in build)
    return {
        "now": now, "policy": policy, "window_days": win, "samples": len(done), "window_done": len(in_win),
        "cycle_p50": percentile(win_cyc, 50), "cycle_p85": percentile(win_cyc, 85), "cycle_p95": percentile(win_cyc, 95),
        "cycle_mean": sum(win_cyc) / len(win_cyc) if win_cyc else None,
        "throughput_week": len(in_win) / (win / 7),
        "done_by_class": {c: sum(1 for i in in_win if (item_class(i) or "none") == c) for c in (*CLASSES, "none")},
        "wip_build": len(build), "wip": len(in_flight), "wip_cap": cap + (1 if expedite_in_build else 0), "runner_queue": runner_queue,
        "flow_efficiency": (1 - total_blocked_win / sum(win_cyc)) if win_cyc and sum(win_cyc) > 0 else None,
        "blocked_days_by_reason": blocked_by_reason,
        "waiting_on_owner": len(waiting), "waiting_on_owner_oldest_days": oldest,
        "_done_by_class": done_by_class, "_done_all": all_cyc,
    }


def little(m):
    """(implied cycle time in days, measured mean, breach). None without enough completed items in the window."""
    if m["window_done"] < LITTLE_MIN_DONE or not m["cycle_mean"]:
        return None
    implied = m["wip"] / (m["throughput_week"] / 7)
    return implied, m["cycle_mean"], implied > m["policy"]["little_tolerance"] * m["cycle_mean"]


def findings(items, m):
    """One plain sentence per policy breach, saying how to fix it. Empty list: the policy holds."""
    now, policy, out = m["now"], m["policy"], []
    open_items = [i for i in items if i["state"] == "open"]
    for i in open_items:
        n = i["number"]
        if parked(i) and not any(PARKED.search(t) for t in i["texts"]):
            out.append(f"#{n} is parked without a reason: comment a line 'Parked: <why>'")
        if parked(i):
            continue
        labels = [lb for lb in i["labels"] if lb.startswith("class:")]
        if stage(i) in STAGES[1:] and item_class(i) is None:
            out.append(f"#{n} has {'no' if not labels else 'more than one'} class label: set exactly one of "
                       + ", ".join(f"class:{c}" for c in CLASSES))
        reasons = {lb[8:] for lb in i["labels"] if lb.startswith("blocked:") and lb[8:] in REASONS}
        if any(is_blocked_label(lb) for lb in i["labels"]) and not reasons:
            out.append(f"#{n} is blocked without a reason: use one of " + ", ".join(f"blocked:{r}" for r in REASONS))
        if reasons - {"waiting-on-owner"} and not any(UNBLOCK.search(t) for t in i["texts"]):
            out.append(f"#{n} is blocked without an owner: comment a line 'Unblock owner: @login'")
        if stage(i) in IN_FLIGHT:
            cls = item_class(i) or "standard"
            limit, src = threshold(cls, m["_done_by_class"], m["_done_all"], policy)
            age = days(now - started_at(i))
            due = next((DUE.match(lb) for lb in i["labels"] if DUE.match(lb)), None)
            why = (f"is {age:.0f} days old, over its {limit:.0f} days ({src})" if age > limit
                   else f"is past its due date {due.group(1)}" if due and now.date().isoformat() > due.group(1) else None)
            if why:
                out.append(f"#{n} ({cls}) {why}: finish it, unblock it, or park it (label parked + 'Parked: <why>')")
    live = [i for i in open_items if not parked(i)]
    build = [i for i in live if stage(i) == "build"]
    in_flight = [i for i in live if stage(i) in IN_FLIGHT]
    blocked_by_reason, total_blocked_win = {}, 0.0
    for i in items:
        for r, s, e in blocked_spans(i, now):
            d = overlap((r, s, e), lo, now)
            if d:
                blocked_by_reason[r or "no reason"] = blocked_by_reason.get(r or "no reason", 0.0) + d
    for i in in_win:
        total_blocked_win += sum(overlap(sp, started_at(i), ts(i["closed_at"])) for sp in blocked_spans(i, now))
    waiting = [i for i in open_items if any(r == "waiting-on-owner" for r, _, _ in blocked_spans(i, now))]
    oldest = max((days(now - min(s for r, s, e in blocked_spans(i, now) if r == "waiting-on-owner")) for i in waiting), default=None)
    queue_high = runner_queue is not None and runner_queue > policy["runner_queue_limit"]
    cap = max(1, policy["wip_cap"] - 1) if queue_high else policy["wip_cap"]
    expedite_in_build = any(item_class(i) == "expedite" for i in build)
    return {
        "now": now, "policy": policy, "window_days": win, "samples": len(done), "window_done": len(in_win),
        "cycle_p50": percentile(win_cyc, 50), "cycle_p85": percentile(win_cyc, 85), "cycle_p95": percentile(win_cyc, 95),
        "cycle_mean": sum(win_cyc) / len(win_cyc) if win_cyc else None,
        "throughput_week": len(in_win) / (win / 7),
        "done_by_class": {c: sum(1 for i in in_win if (item_class(i) or "none") == c) for c in (*CLASSES, "none")},
        "wip_build": len(build), "wip": len(in_flight), "wip_cap": cap + (1 if expedite_in_build else 0), "runner_queue": runner_queue,
        "flow_efficiency": (1 - total_blocked_win / sum(win_cyc)) if win_cyc and sum(win_cyc) > 0 else None,
        "blocked_days_by_reason": blocked_by_reason,
        "waiting_on_owner": len(waiting), "waiting_on_owner_oldest_days": oldest,
        "_done_by_class": done_by_class, "_done_all": all_cyc,
    }


def little(m):
    """(implied cycle time in days, measured mean, breach). None without enough completed items in the window."""
    if m["window_done"] < LITTLE_MIN_DONE or not m["cycle_mean"]:
        return None
    implied = m["wip"] / (m["throughput_week"] / 7)
    return implied, m["cycle_mean"], implied > m["policy"]["little_tolerance"] * m["cycle_mean"]


def findings(items, m):
    """One plain sentence per policy breach, saying how to fix it. Empty list: the policy holds."""
    now, policy, out = m["now"], m["policy"], []
    open_items = [i for i in items if i["state"] == "open"]
    for i in open_items:
        n = i["number"]
        if parked(i) and not any(PARKED.search(t) for t in i["texts"]):
            out.append(f"#{n} is parked without a reason: comment a line 'Parked: <why>'")
        if parked(i):
            continue
        labels = [lb for lb in i["labels"] if lb.startswith("class:")]
        if stage(i) in STAGES[1:] and item_class(i) is None:
            out.append(f"#{n} has {'no' if not labels else 'more than one'} class label: set exactly one of "
                       + ", ".join(f"class:{c}" for c in CLASSES))
        for r, _, _ in blocked_spans(i, now):
            if r is None and any(is_blocked_label(lb) for lb in i["labels"]):
                out.append(f"#{n} is blocked without a reason: use blocked:<{'|'.join(REASONS)}>")
                break
        if any(r not in (None, "waiting-on-owner") for r, _, e in blocked_spans(i, now) if e == now) \
                and not any(UNBLOCK.search(t) for t in i["texts"]):
            out.append(f"#{n} is blocked without an owner: comment a line 'Unblock owner: @login'")
        if stage(i) in IN_FLIGHT:
            cls = item_class(i) or "standard"
            limit, src = threshold(cls, m["_done_by_class"], m["_done_all"], policy)
            age = days(now - started_at(i))
            due = next((DUE.match(lb) for lb in i["labels"] if DUE.match(lb)), None)
            overdue = bool(due) and now.date().isoformat() > due.group(1)
            if age > limit or overdue:
                out.append(f"#{n} ({cls}) is {age:.0f} days old, over its {limit:.0f} days ({src})" if age > limit
                           else f"#{n} is past its due date {due.group(1)}"
                           + ": finish it, unblock it, or park it (label parked + 'Parked: <why>')")
                if age > limit:
                    out[-1] += ": finish it, unblock it, or park it (label parked + 'Parked: <why>')"
    live = [i for i in open_items if not parked(i)]
    if sum(1 for i in live if item_class(i) == "expedite") > 1:
        out.append("more than one class:expedite item is open: only one may pre-empt at a time")
    if m["wip_build"] > m["wip_cap"]:
        out.append(f"{m['wip_build']} items in Build, cap is {m['wip_cap']}: stop pulling and help finish")
    lt = little(m)
    if lt and lt[2]:
        out.append(f"Little's law: {m['wip']} in flight at {m['throughput_week']:.1f} per week implies {lt[0]:.0f} days "
                   f"per item, measured {lt[1]:.0f}: stop pulling until WIP drops")
    return out


def _d(v, unit="d"):
    return "n/a" if v is None else f"{v:.1f}{unit}"


def render(m, items, found):
    """Markdown lines of the flow section of the weekly report."""
    lt = little(m)
    lines = [f"### Flow metrics (last {m['window_days']} days, {m['window_done']} items done, {m['samples']} samples for thresholds)", "",
             "| Metric | Value |", "|---|---|",
             f"| Cycle time p50 / p85 / p95 | {_d(m['cycle_p50'])} / {_d(m['cycle_p85'])} / {_d(m['cycle_p95'])} |",
             f"| Throughput | {m['throughput_week']:.1f} per week ({', '.join(f'{c} {n}' for c, n in m['done_by_class'].items() if n) or 'none done'}) |",
             f"| WIP in flight / in Build / cap | {m['wip']} / {m['wip_build']} / {m['wip_cap']}"
             + (f" (runner queue {m['runner_queue']})" if m["runner_queue"] is not None else "") + " |",
             "| Little's law (WIP / throughput vs measured) | "
             + ("not enough data" if lt is None else f"{lt[0]:.1f}d vs {lt[1]:.1f}d, {'BREACH' if lt[2] else 'ok'}") + " |",
             "| Flow efficiency (active / cycle) | " + ("n/a" if m["flow_efficiency"] is None else f"{m['flow_efficiency']:.0%}") + " |",
             "| Blocked days by reason | " + (", ".join(f"{r} {d:.1f}" for r, d in sorted(m["blocked_days_by_reason"].items())) or "none") + " |",
             f"| Waiting on owner | {m['waiting_on_owner']}, oldest {_d(m['waiting_on_owner_oldest_days'])} |", ""]
    lines += ["**Policy breaches:**"] + [f"- {f}" for f in found] if found else ["**Flow policy holds.**"]
    return lines


def fetch(pages, get, now):
    """Items from the REST API. `pages(path)` returns all pages of a repo-relative list path, `get(path)` one JSON value.
    Reads every open issue and the issues closed in the last FETCH_DAYS days (one events call each, comments for open ones),
    and the number of queued Actions runs (None when it cannot be read)."""
    since = (now - datetime.timedelta(days=FETCH_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    raw = pages("issues?state=open") + pages(f"issues?state=closed&since={since}")
    items = []
    for r in raw:
        if "pull_request" in r or (r["state"] == "closed" and (r.get("closed_at") or "") < since):
            continue
        n = r["number"]
        events = [{"label": e["label"]["name"], "action": e["event"], "at": e["created_at"]}
                  for e in pages(f"issues/{n}/events") if e.get("event") in ("labeled", "unlabeled") and e.get("label")]
        texts = [r.get("body") or ""] + ([c.get("body") or "" for c in pages(f"issues/{n}/comments")] if r["state"] == "open" else [])
        items.append({"number": n, "title": r.get("title") or "", "state": r["state"], "state_reason": r.get("state_reason"),
                      "labels": [lb["name"] for lb in r.get("labels", [])], "created_at": r["created_at"],
                      "closed_at": r.get("closed_at"), "assignees": [a["login"] for a in r.get("assignees", [])],
                      "texts": texts, "events": events})
    try:
        queue = (get("actions/runs?status=queued&per_page=1") or {}).get("total_count")
    except Exception:  # best effort: needs actions: read
        queue = None
    return {"items": items, "runner_queue": queue}
