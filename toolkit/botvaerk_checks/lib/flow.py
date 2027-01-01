"""Flow metrics and flow-policy findings from issues, their label events and comments. Pure functions, stdlib only.

The policy lives in `plugins/botvaerk/skills/flow/references/flow-policies.md`. An item is a plain dict:
{number, state, state_reason, labels, created_at, closed_at, texts, events}, where `events` is a
chronological list of {label, action ("labeled" | "unlabeled"), at}. Cycle time and throughput come from merged pull
requests, `prs`: [{created_at, merged_at}] (labels move instantly when bots set them, so label times say nothing about
elapsed work). Cycle time and throughput count merged PRs, WIP and age count issues: the two are never mixed. `fetch()`
builds both from the GitHub REST API (the caller passes the HTTP functions, so tests and the report share one code path).
No forecasting.
"""
import datetime
import math
import re
import sys

CLASSES = ("expedite", "defect", "standard", "intangible")
REASONS = ("waiting-on-owner", "ci-queue", "conflict", "other-thread", "external")
STAGES = ("new", "ready", "build", "validate", "deliver", "operate")
IN_FLIGHT = ("build", "validate")
DEFAULTS = {
    "wip_cap": None, "wip_cap_short": 5, "wip_cap_medium": 3, "wip_cap_long": 2, "queue_short_below": 5, "queue_long_above": 15,
    "wait_short_minutes": 1, "wait_long_minutes": 5, "owner_wait_hours": 2, "intangible_quota": 20, "quota_tolerance": 5, "size_cap": 1000, "split_min_age": 1, "default_class": "standard",
    "target_age": {"expedite": 1, "defect": 5, "standard": 14, "intangible": 30},
}
PARKED = re.compile(r"^\s*Parked:\s*\S", re.M)
UNBLOCK = re.compile(r"^\s*Unblock owner:\s*@?\w", re.M)
FETCH_DAYS = 90  # closed issues older than this are not read
WINDOW_DAYS = 28
SIZE_LOOKUPS = 100  # per run, newest closed first: the hourly report must stay well inside the API's hourly limit
WAIT_MARK = "<!-- botvaerk:owner-wait "  # the owner-wait notice of scripts/flow_report.py; never an item's text
CLOSES = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s*:?\s+#(\d+)", re.I)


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
    Names: WIP cap short/medium/long, WIP cap (old name: overrides medium), Queue short below, Queue long above, Wait short minutes, Wait long minutes, Intangible quota, Quota tolerance, Size cap, Split min age (days, may be fractional), Target age <class> (days)."""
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
            key = name.replace(" ", "_")
            p[key] = num if key in ("split_min_age", "owner_wait_hours", "wait_short_minutes", "wait_long_minutes") else int(num)
    return p


def stage(item):
    known = [lb[6:] for lb in item["labels"] if lb.startswith("stage:") and lb[6:] in STAGES]
    return max(known, key=STAGES.index) if known else None


def item_class(item):
    found = [lb[6:] for lb in item["labels"] if lb.startswith("class:") and lb[6:] in CLASSES]
    return found[0] if len(found) == 1 else None


def default_class(labels, repo_default="standard"):
    """Class of an item for the quotas: a single class:* label wins, else bug -> defect, else the repo default."""
    found = [lb[6:] for lb in labels if lb.startswith("class:") and lb[6:] in CLASSES]
    if len(found) == 1:
        return found[0]
    return "defect" if "bug" in labels else repo_default


def started_at(item):
    """When work began: the first stage:build label event, else the first stage:ready one, else creation (a backlog item
    is not old on arrival)."""
    for name in ("stage:build", "stage:ready"):
        at = [e["at"] for e in item["events"] if e["label"] == name and e["action"] == "labeled"]
        if at:
            return ts(min(at))
    return ts(item["created_at"])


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


def overlap(span, lo, hi):
    return max(0.0, days(min(span[2], hi) - max(span[1], lo)))


def parked(item):
    return "parked" in item["labels"]


try:  # the merge bot's protected-path list; without it only the areas count
    from botvaerk_merge_bot import PROTECTED_PREFIXES
except ImportError:
    PROTECTED_PREFIXES = ()


def complexity(paths):
    """Distinct areas (first two path segments) touched, plus 5 per protected-path file. 1 for no files."""
    areas = {"/".join(p.split("/")[:2]) for p in paths}
    return max(1, len(areas)) + 5 * sum(1 for p in paths if p.startswith(PROTECTED_PREFIXES))


def size_weight(additions, deletions, changed_files, cap, paths=()):
    """Weight of a finished item: changed lines plus 10 per changed file plus 20 per complexity point beyond the first,
    at least 1 and at most `cap`."""
    return min(cap, max(1, additions + deletions + 10 * changed_files + 20 * (complexity(paths) - 1)))


def wip_cap(policy, runner_queue=None, waits=None):
    """Adaptive Build cap from the queued-run count and, when known, the queued runs' waits in minutes. Unknown count: medium.
    Without waits the count alone decides. (Runner pool down is not read: no cheap signal.)"""
    medium = policy["wip_cap"] or policy["wip_cap_medium"]
    if runner_queue is None:
        return medium
    if runner_queue > policy["queue_long_above"] or (waits and max(waits) > policy["wait_long_minutes"]):
        return policy["wip_cap_long"]
    if runner_queue < policy["queue_short_below"] and (not waits or percentile(waits, 50) < policy["wait_short_minutes"]):
        return policy["wip_cap_short"]
    return medium


def metrics(items, now, policy, runner_queue=None, prs=(), waiting=(), queue_waits=None):
    lo = now - datetime.timedelta(days=WINDOW_DAYS)
    in_win = [p for p in prs if p.get("merged_at") and ts(p["merged_at"]) >= lo]
    win_cyc = [days(ts(p["merged_at"]) - ts(p["created_at"])) for p in in_win]
    open_items = [i for i in items if i["state"] == "open"]
    live = [i for i in open_items if not parked(i)]
    build = [i for i in live if stage(i) == "build"]
    blocked_by_reason = {}
    for i in items:
        for sp in blocked_spans(i, now):
            d = overlap(sp, lo, now)
            if d:
                blocked_by_reason[sp[0] or "no reason"] = blocked_by_reason.get(sp[0] or "no reason", 0.0) + d
    waiting_issues = {i["number"]: max(s for r, s, _ in blocked_spans(i, now) if r == "waiting-on-owner")  # the current wait
                      for i in open_items if "blocked:waiting-on-owner" in i["labels"]}
    waiting_since = list(waiting_issues.values())
    limit = datetime.timedelta(hours=policy["owner_wait_hours"])
    waits = [(n, "issue", s) for n, s in waiting_issues.items()] + [(w["number"], w["kind"], ts(w["since"])) for w in waiting]
    waiting_over = [{"number": n, "kind": k, "since": s.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
                    for n, k, s in waits if now - s > limit]
    dflt = policy.get("default_class", "standard")
    done = [(default_class(i["labels"], dflt), i.get("size", 1), "size" not in i) for i in items if i["state"] == "closed" and i.get("state_reason") == "completed"
            and i.get("closed_at") and ts(i["closed_at"]) >= lo
            and default_class(i["labels"], dflt) != "expedite"]  # expedite sits outside the quotas
    sized = [i for i in items if "size" in i and i["state"] == "closed" and i.get("state_reason") == "completed"
             and i.get("closed_at") and item_class(i)]
    history = [i["size"] for i in sized]  # the band comes from the whole fetched history, so the window can breach it
    weights = [i["size"] for i in sized if ts(i["closed_at"]) >= lo]
    band = (percentile(history, 15), percentile(history, 85)) if len(history) >= 8 else None
    cap = wip_cap(policy, runner_queue, queue_waits)
    if any(item_class(i) == "expedite" for i in build):
        cap += 1
    return {
        "now": now, "policy": policy, "window_days": WINDOW_DAYS, "window_done": len(in_win),
        "cycle_p50": percentile(win_cyc, 50), "cycle_p85": percentile(win_cyc, 85), "cycle_p95": percentile(win_cyc, 95),
        "throughput_week": len(in_win) / (WINDOW_DAYS / 7),
        "wip_build": len(build), "wip": sum(1 for i in live if stage(i) in IN_FLIGHT), "wip_cap": cap, "runner_queue": runner_queue,
        "window_classed": len(done), "window_unsized": sum(u for _, _, u in done), "weighted": len(weights), "band": band,
        "small_items": sum(1 for w in weights if w < band[0]) if band else None,
        "large_items": sum(1 for w in weights if w > band[1]) if band else None,
        **{f"{c}_share": 100 * sum(w for k, w, _ in done if k == c) / sum(w for _, w, _ in done) if done else None
           for c in ("intangible", "defect", "standard")},
        "blocked_days_by_reason": blocked_by_reason,
        "waiting_on_owner": len(waiting_since), "waiting_on_owner_oldest_days": days(now - min(waiting_since)) if waiting_since else None,
        "waiting_over": waiting_over,
    }


def findings(items, m):
    """One plain sentence per policy breach, saying how to fix it. Empty list: the policy holds."""
    now, policy, out = m["now"], m["policy"], []
    open_items = [i for i in items if i["state"] == "open"]
    for i in open_items:
        n = i["number"]
        if parked(i):
            if not any(PARKED.search(t) for t in i["texts"]):
                out.append(f"#{n} is parked without a reason: comment a line 'Parked: <why>'")
            continue
        classes = [lb for lb in i["labels"] if lb.startswith("class:")]
        if stage(i) in STAGES[1:] and item_class(i) is None:  # open issues only: no backfilling of history
            out.append(f"#{n} has {'no' if not classes else 'more than one'} class label: set exactly one of "
                       + ", ".join(f"class:{c}" for c in CLASSES))
        reasons = {lb[8:] for lb in i["labels"] if lb.startswith("blocked:") and lb[8:] in REASONS}
        if any(is_blocked_label(lb) for lb in i["labels"]) and not reasons:
            out.append(f"#{n} is blocked without a reason: use one of " + ", ".join(f"blocked:{r}" for r in REASONS))
        if reasons - {"waiting-on-owner"} and not any(UNBLOCK.search(t) for t in i["texts"]):
            out.append(f"#{n} is blocked without an owner: comment a line `Unblock owner: @login`")
        if stage(i) in IN_FLIGHT:
            cls = item_class(i) or "standard"
            limit, age = policy["target_age"][cls], days(now - started_at(i))
            if age > limit:
                out.append(f"#{n} ({cls}) is {age:.0f} days old, over its {limit:.0f} days: finish it, unblock it, or park it (label parked + 'Parked: <why>')")
            elif m["window_done"] >= 5 and m["cycle_p85"] is not None and age > max(m["cycle_p85"], policy["split_min_age"]):
                out.append(f"#{n} has run {age:.0f} days, over the PR cycle-time p85 of {m['cycle_p85']:.1f} days: split it into smaller items")
    hours = policy["owner_wait_hours"]
    for w in m["waiting_over"]:  # no age in the text: the breach key stays stable while it waits
        n = w["number"]
        out.append(f"{'PR' if w['kind'] == 'pr' else 'issue'} #{n} waits on the owner for over {hours:g} hours: "
                   "review it, or tell the owner why it is not ready")
    if sum(1 for i in open_items if item_class(i) == "expedite" and not parked(i)) > 1:
        out.append("more than one class:expedite item is open: only one may pre-empt at a time")
    if m["wip_build"] > m["wip_cap"]:
        out.append(f"{m['wip_build']} items in Build, cap is {m['wip_cap']}: stop pulling and help finish")
    ready = [i for i in open_items if stage(i) == "ready" and not parked(i) and not any(is_blocked_label(lb) for lb in i["labels"])]
    if ready and m["wip_build"] < m["wip_cap"]:  # agent threads are free capacity: an open slot with ready work is idle capacity
        out.append(f"Build has {m['wip_build']} of {m['wip_cap']} slots in use while {len(ready)} items are ready: "
                   "pull the next item now (swarm the current goal first, then intangible)")
    share, quota, tol = m["intangible_share"], policy["intangible_quota"], policy["quota_tolerance"]
    if m["window_classed"] >= 5:
        if share < quota - tol:
            out.append(f"intangible is {share:.0f}% of finished work by size, below its {quota}% quota: pull an intangible item next")
        elif share > quota + tol:
            out.append(f"intangible is {share:.0f}%, over its {quota}% quota: pull defect or standard next")
    if m["band"]:
        for key, text in (("small_items", "work is cut too small: bundle related small items into one PR"),
                          ("large_items", "work is cut too large: split large items until they fit the band")):
            if m[key] > 0.3 * m["weighted"]:
                out.append(f"{m[key]} of {m['weighted']} finished items are {'under' if key == 'small_items' else 'over'} the weight band "
                           f"{m['band'][0]}-{m['band'][1]}: {text}")
    return out


MENTION = re.compile(r"(?<![\w`@])@(\w[\w-]*)")


def defang(text):
    """Wrap every @login outside backticks in backticks, so flow text never becomes a live GitHub mention."""
    return "`".join(part if i % 2 else MENTION.sub(r"`@\1`", part) for i, part in enumerate(text.split("`")))


def _d(v, unit="d"):
    return "n/a" if v is None else f"{v:.1f}{unit}"


def render(m, items, found):
    """Markdown lines of the flow section of the weekly report."""
    lines = [f"### Flow metrics (last {m['window_days']} days, per merged PR; WIP and age per issue)", "",
             "| Metric | Value |", "|---|---|",
             f"| PR cycle time p50 / p85 / p95 (opened to merged) | {_d(m['cycle_p50'])} / {_d(m['cycle_p85'])} / {_d(m['cycle_p95'])} |",
             f"| Throughput (merged PRs) | {m['throughput_week']:.1f} per week |",
             f"| WIP in flight / in Build / cap | {m['wip']} / {m['wip_build']} / {m['wip_cap']}"
             + (f" (runner queue {m['runner_queue']})" if m["runner_queue"] is not None else "") + " |",
             "| Blocked days by reason | " + (", ".join(f"{r} {d:.1f}" for r, d in sorted(m["blocked_days_by_reason"].items())) or "none") + " |",
             "| Class share of finished work (by size, expedite excluded) | "
             + ("n/a" if m["intangible_share"] is None else
                f"intangible {m['intangible_share']:.0f}% (quota {m['policy']['intangible_quota']}) / defect {m['defect_share']:.0f}% / "
                f"standard {m['standard_share']:.0f}%") + f" of {m['window_classed']} items"
             + (f" ({m['window_unsized']} of {m['window_classed']} finished items unsized, each weighs 1)" if m["window_unsized"] else "") + " |",
             "| Weight band p15-p85 / small (bundle candidates) / large (split candidates) | "
             + (f"{m['band'][0]}-{m['band'][1]} / {m['small_items']} of {m['weighted']} / {m['large_items']} of {m['weighted']}"
                if m["band"] else f"n/a (needs 8 weighted finished items, has {m['weighted']})") + " |",
             f"| Waiting on owner | {m['waiting_on_owner']}, oldest {_d(m['waiting_on_owner_oldest_days'])} |", ""]
    lines += ["**Policy breaches:**"] + [f"- {f}" for f in found] if found else ["**Flow policy holds.**"]
    return [defang(ln) for ln in lines]


GREEN = ("success", "neutral", "skipped")


def _green_runs(p, get):
    """The check-runs on the PR head when there is at least one and all are completed green, else []."""
    runs = (get(f"commits/{p['head']['sha']}/check-runs?per_page=100") or {}).get("check_runs") or []
    return runs if runs and all(r.get("status") == "completed" and r.get("conclusion") in GREEN for r in runs) else []


def owner_waits(pages, get, owners):
    """[{number, kind: pr, since}] of open PRs that wait on an owner, one entry per PR: a non-draft PR from a non-bot author with a review requested
    from one (since the latest request or ready-for-review event); or one that targets main (only the
    owner merges main) with all checks green (since it was both ready and green). A PR labelled `merge:ready` waits on the merge bot and is left out. Best effort: any API error leaves the rest out."""
    owners, out = {o.lower() for o in owners}, []
    try:
        for p in pages("pulls?state=open"):
            n = p["number"]
            if not p.get("draft"):
                user = p.get("user") or {}
                if user.get("type") == "Bot" or (user.get("login") or "").lower().endswith("[bot]"):
                    continue
                if any(label.get("name") == "merge:ready" for label in p.get("labels") or []):
                    continue
                if owners & {(r.get("login") or "").lower() for r in p.get("requested_reviewers") or []}:
                    at = [e["created_at"] for e in pages(f"issues/{n}/events")
                          if e.get("event") == "ready_for_review"
                          or (e.get("event") == "review_requested" and ((e.get("requested_reviewer") or {}).get("login") or "").lower() in owners)]
                    out.append({"number": n, "kind": "pr", "since": max(at) if at else p["created_at"]})
                    continue
                if p["base"]["ref"] != "main":
                    continue
                runs = _green_runs(p, get)
                if runs:
                    ready = [e["created_at"] for e in pages(f"issues/{n}/events") if e.get("event") == "ready_for_review"]
                    out.append({"number": n, "kind": "pr",
                                "since": max([max(ready) if ready else p["created_at"]] + [r["completed_at"] for r in runs])})
    except Exception:  # best effort
        pass
    return out


def fetch(pages, get, now, size_cap=DEFAULTS["size_cap"], owners=()):
    """Items from the REST API. `pages(path)` returns all pages of a repo-relative list path, `get(path)` one JSON value.
    Reads every open issue and the issues closed in the last FETCH_DAYS days (events only for in-flight or blocked or parked items, comments only for open blocked or parked ones: the labels of the list call decide, to spare the API budget),
    `waiting`: open PRs waiting on one of `owners` (best effort, see `owner_waits`), the merged PRs among the same list (no extra calls; one `pulls/{n}` call (and `pulls/{n}/files`, unless the lines and files alone reach `size_cap`) for each of the newest SIZE_LOOKUPS completed, classed issues that a merged PR closes, to size it; the rest and failed lookups get no `size`), and the queued Actions runs: their count and their waits in minutes (None when they cannot be read; the waits cover the first 100 runs)."""
    since = (now - datetime.timedelta(days=FETCH_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    raw = pages("issues?state=open") + pages(f"issues?state=closed&since={since}")
    items, prs, closer, sizable = [], [], {}, []
    for r in raw:  # first pass: which merged PR closes which issue
        if r.get("pull_request", {}).get("merged_at"):
            for k in CLOSES.findall(f"{r.get('title') or ''}\n{r.get('body') or ''}"):
                closer.setdefault(int(k), r["number"])
    for r in raw:
        if "pull_request" in r:
            if r["pull_request"].get("merged_at"):
                prs.append({"created_at": r["created_at"], "merged_at": r["pull_request"]["merged_at"]})
            continue
        if r["state"] == "closed" and (r.get("closed_at") or "") < since:
            continue
        n = r["number"]
        labels = [lb["name"] for lb in r.get("labels", [])]
        held = any(is_blocked_label(lb) or lb == "parked" for lb in labels)
        flying = any(lb in ("stage:build", "stage:validate") for lb in labels)
        events = [{"label": e["label"]["name"], "action": e["event"], "at": e["created_at"]}
                  for e in (pages(f"issues/{n}/events") if flying or held else [])
                  if e.get("event") in ("labeled", "unlabeled") and e.get("label")]
        texts = [r.get("body") or ""] + ([c.get("body") or "" for c in pages(f"issues/{n}/comments") if WAIT_MARK not in (c.get("body") or "")]
                                        if held and r["state"] == "open" else [])
        item = {"number": n, "state": r["state"], "state_reason": r.get("state_reason"),
                "labels": labels, "created_at": r["created_at"],
                "closed_at": r.get("closed_at"),
                "texts": texts, "events": events}
        if (r["state"] == "closed" and r.get("state_reason") == "completed" and n in closer
                and any(lb.startswith("class:") for lb in labels)):
            sizable.append(item)
        items.append(item)
    failed = []
    for item in sorted(sizable, key=lambda i: i["closed_at"], reverse=True)[:SIZE_LOOKUPS]:
        k = closer[item["number"]]
        try:
            pr = get(f"pulls/{k}")
            counts = pr["additions"], pr["deletions"], pr["changed_files"]
            paths = []
            if size_weight(*counts, size_cap) < size_cap:  # at the cap the paths cannot change the weight
                try:
                    paths = [f["filename"] for f in pages(f"pulls/{k}/files")]
                except Exception:  # size without complexity
                    pass
            item["size"] = size_weight(*counts, size_cap, paths)
        except Exception as e:  # best effort: the item stays unsized
            failed.append(f"PR {k}: {getattr(e, 'code', None) or getattr(e, 'status', None) or e}")
    if failed:
        print(f"::warning::{len(failed)} PR size lookups failed, first {failed[0]}", file=sys.stderr)
    try:
        runs = get("actions/runs?status=queued&per_page=100") or {}
        queue = runs.get("total_count")
        waits = [days(now - ts(r["created_at"])) * 1440 for r in runs.get("workflow_runs") or []] if queue is not None else None
    except Exception:  # best effort: needs actions: read
        queue, waits = None, None
    return {"items": items, "prs": prs, "runner_queue": queue, "queue_waits": waits, "waiting": owner_waits(pages, get, owners)}
