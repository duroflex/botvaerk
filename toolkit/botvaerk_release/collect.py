"""Facts about landed PRs, read-only. Cost: 4 GETs per PR (PR, comments, files, check runs) plus 2 per distinct closed issue."""
import re
from datetime import datetime

from botvaerk_merge_bot import ApiError

CLOSES_RE = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)", re.I)
TYPE_RE = re.compile(r"^(\w+)(?:\([^)]*\))?!?:\s*")
BUILT_RE = re.compile(r"^Built by:\s*(.+?)\s*\|\s*(.+?)\s*$", re.I | re.M)
QA_BY_RE = re.compile(r"^QA by:\s*(.+?)\s*\|\s*(.+?)\s*$", re.I | re.M)
VERDICT_RE = re.compile(r"^Verdict:\s*(PASS|FAIL)\b", re.I | re.M)
REVIEWED_RE = re.compile(r"^Reviewed head:\s*([0-9a-f]{7,40})", re.I | re.M)
BAD = ("failure", "timed_out", "cancelled", "action_required", "startup_failure")


def minutes_between(start, end):
    try:
        a, b = (datetime.fromisoformat(s.replace("Z", "+00:00")) for s in (start, end))
    except (AttributeError, ValueError):
        return None
    return (b - a).total_seconds() / 60


def kind_of(title, branch, cfg):
    """sync | chore | fix | feature, from a bot sync title, the conventional-commit prefix, or the branch type."""
    if re.search(cfg["sync_title_regex"], title.strip(), re.I) or branch in cfg["sync_head_branches"]:
        return "sync"
    m = TYPE_RE.match(title) or re.match(r"claude/(\w+?)-", branch or "")
    typ = m.group(1).lower() if m else ""
    return "chore" if typ in cfg["chore_types"] else "fix" if typ == "fix" else "feature"


def model_key(text):
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def qa_facts(comments, body, head_sha):
    """The newest `### QA report` comment: who, which model, verdict; plus the builder model (QA comment first, then PR body)."""
    reports = [c["body"] for c in comments if "### QA report" in (c.get("body") or "")]
    builder = BUILT_RE.search(reports[-1] if reports else "") or BUILT_RE.search(body or "")
    out = {"state": "missing", "by": None, "model": None, "builder_model": builder.group(2) if builder else None,
           "same_model": False, "stale": False}
    if not reports:
        return out
    text = reports[-1]
    by, verdict, seen = QA_BY_RE.search(text), VERDICT_RE.search(text), REVIEWED_RE.search(text)
    out.update(state=verdict.group(1).lower() if verdict else "missing",   # a report with no verdict counts as missing
               by=by.group(1) if by else None, model=by.group(2) if by else None)
    out["same_model"] = bool(out["model"] and out["builder_model"]) and model_key(out["model"]) == model_key(out["builder_model"])
    out["stale"] = bool(seen and head_sha and not head_sha.startswith(seen.group(1).lower()))
    return out


def check_state(runs, name):
    """pass | fail | running | missing for one check run name. The newest run that was not skipped decides (a green re-run
    replaces an older red or cancelled one); skipped-only counts as missing."""
    live = [r for r in runs if r.get("name") == name and r.get("conclusion") != "skipped"]
    if not live:
        return "missing"
    last = max(live, key=lambda r: r.get("id", 0))
    if last.get("status") != "completed":
        return "running"
    return "fail" if last.get("conclusion") in BAD else "pass"


def mutation_score(runs, cfg):
    rx = re.compile(cfg["mutation_regex"], re.I)
    for r in runs:
        out = r.get("output") or {}
        m = rx.search(f"{out.get('title') or ''}\n{out.get('summary') or ''}")
        if m:
            return int(m.group(1))
    return None


def waivers(labels, texts, cfg, files=()):
    """Explicit acceptances only: a waiver label, a configured text, or added lines in an accepted-risks file."""
    found = [f"label {x}" for x in labels if x in cfg["waiver_labels"]]
    found += [f"adds to {f['filename']}" for f in files
              if f["filename"] in cfg["accepted_risk_files"] and f.get("additions", 1) > 0]
    blob = "\n".join(texts)
    return found + [f"text \"{t}\"" for t in cfg["waiver_texts"] if t.lower() in blob.lower()]


def is_revert(title):
    return bool(re.match(r"^(?:\w+(?:\([^)]*\))?:\s*)?revert\b", title.strip(), re.I))


def outcome_of(api, number, cache):
    """Title of the closed issue's parent issue, else its milestone, else the issue itself. Cached per issue."""
    if number not in cache:
        issue = api.get(f"/repos/{api.repo}/issues/{number}")
        try:
            parent = api.get(f"/repos/{api.repo}/issues/{number}/parent").get("title")
        except ApiError as e:
            if e.status != 404:   # 404: no parent, or sub-issues not available here
                raise
            parent = None
        cache[number] = parent or (issue.get("milestone") or {}).get("title") or issue.get("title")
    return cache[number]


def pr_facts(api, number, cfg, issues):
    pr = api.get(f"/repos/{api.repo}/pulls/{number}")
    body, sha = pr.get("body") or "", pr["head"]["sha"]
    comments = api.paged(f"/repos/{api.repo}/issues/{number}/comments")
    file_rows = api.paged(f"/repos/{api.repo}/pulls/{number}/files")
    files = [f["filename"] for f in file_rows]
    runs = api.paged(f"/repos/{api.repo}/commits/{sha}/check-runs", "check_runs")
    labels = [x["name"] for x in pr.get("labels", [])]
    closes = CLOSES_RE.search(body)
    title = pr["title"]
    return {
        "number": number, "url": pr.get("html_url", ""), "title": title, "author": (pr.get("user") or {}).get("login"),
        "kind": kind_of(title, pr["head"].get("ref"), cfg), "labels": labels,
        "is_revert": is_revert(title), "mentions": sorted({int(n) for n in re.findall(r"#(\d+)", f"{title}\n{body}")} - {number}),
        "merged": bool(pr.get("merged_at")), "created_at": pr.get("created_at"), "merged_at": pr.get("merged_at"),
        "cycle_minutes": minutes_between(pr.get("created_at"), pr.get("merged_at")),
        "reverted": any(x in cfg["revert_labels"] for x in labels),
        "closes": int(closes.group(1)) if closes else None,
        "outcome": outcome_of(api, int(closes.group(1)), issues) if closes else None,
        "qa": qa_facts(comments, body, sha),
        "checks": {label: check_state(runs, name) for label, name in cfg["checks"].items()},
        "mutation": mutation_score(runs, cfg),
        "waivers": waivers(labels, [body] + [c.get("body") or "" for c in comments], cfg, file_rows),
        "risky_files": sorted(f for f in files if f.startswith(tuple(cfg["risky_paths"]))),
    }


def gather(api, pr_numbers, cfg):
    """Facts for each PR number, in the given order."""
    issues = {}
    return [pr_facts(api, n, cfg, issues) for n in pr_numbers]
