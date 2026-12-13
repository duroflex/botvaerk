"""Facts about landed PRs, read-only. Cost: 4 GETs per PR (PR, comments, files, check runs) plus 1 when it has a trusted QA report (head commit date), plus 2 per distinct closed issue."""
import re
from datetime import datetime

from botvaerk_merge_bot import ApiError

CLOSES_RE = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)", re.I)
TYPE_RE = re.compile(r"^(\w+)(?:\([^)]*\))?!?:\s*")
BUILT_RE = re.compile(r"^Built by:\s*(.+?)\s*\|\s*(.+?)\s*$", re.I | re.M)
QA_BY_RE = re.compile(r"^QA by:\s*(.+?)\s*\|\s*(.+?)\s*$", re.I | re.M)
VERDICT_RE = re.compile(r"^Verdict:\s*(PASS|FAIL)\b", re.I | re.M)
REVIEWED_RE = re.compile(r"^Reviewed head:\s*([0-9a-f]{7,40})", re.I | re.M)
FAMILY_RE = re.compile(r"(fable|opus|sonnet|haiku)", re.I)
VERSION_AFTER_RE = re.compile(r"(?:fable|opus|sonnet|haiku)[\s_-]*v?(\d{1,2}(?:[._-]\d{1,2})?)(?!\d)", re.I)
VERSION_BEFORE_RE = re.compile(r"(?<!\d)(\d{1,2}(?:[._-]\d{1,2})?)[\s_-]*(?:fable|opus|sonnet|haiku)", re.I)
QA_HEADER_RE = re.compile(r"^### QA report\b", re.M)
REVERTS_SHA_RE = re.compile(r"this reverts commit\s+([0-9a-f]{7,40})", re.I)
# only `success` passes; these are "did not run" (stale never produced a result), everything else that is not success is a failure
NOT_RUN = ("skipped", "stale")


def minutes_between(start, end):
    try:
        a, b = (datetime.fromisoformat(s.replace("Z", "+00:00")) for s in (start, end))
    except (AttributeError, ValueError):
        return None
    return (b - a).total_seconds() / 60


def is_sync(title, head_ref, same_repo, cfg):
    """A sync only if its head is the default branch of this same repo (not a fork's `main`), or the title fully matches an anchored regex."""
    if same_repo and head_ref in cfg["sync_head_branches"]:
        return True
    return any(re.fullmatch(rx, title.strip(), re.I) for rx in cfg["sync_title_regexes"])


def kind_of(title, branch, cfg, same_repo=True):
    """sync | chore | fix | feature, from the strict sync rule, the conventional-commit prefix, or the branch type."""
    if is_sync(title, branch, same_repo, cfg):
        return "sync"
    m = TYPE_RE.match(title) or re.match(r"claude/(\w+?)-", branch or "")
    typ = m.group(1).lower() if m else ""
    return "chore" if typ in cfg["chore_types"] else "fix" if typ == "fix" else "feature"


def model_id(text):
    """(family, version) of a model string: 'claude-opus-5-5' and 'Opus 5.5' both give ('opus', '5.5'). Family None if unknown."""
    text = text or ""
    fam = FAMILY_RE.search(text)
    if not fam:
        return None, None
    ver = VERSION_AFTER_RE.search(text) or VERSION_BEFORE_RE.search(text)
    return fam.group(1).lower(), re.sub(r"[_-]", ".", ver.group(1)) if ver else None


def same_model(a, b):
    """True if both name the same family and the versions are equal or one is missing; None if a family is unknown."""
    (fa, va), (fb, vb) = model_id(a), model_id(b)
    if not fa or not fb:
        return None
    return fa == fb and (va == vb or va is None or vb is None)


def parse_time(text):
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None


def qa_facts(comments, body, head_sha, cfg, commit_date=None):
    """The newest `### QA report` comment from a trusted author: verdict, models, independence, freshness.
    The builder model comes from the PR body `Built by:`, else from the QA comment."""
    mine = [c for c in comments if QA_HEADER_RE.search(c.get("body") or "")]
    reports = [c for c in mine if c.get("author_association") in cfg["qa_trusted_associations"]]
    text = reports[-1]["body"] if reports else ""
    builder = BUILT_RE.search(body or "") or BUILT_RE.search(text)
    out = {"state": "missing", "untrusted_only": bool(mine and not reports), "by": None, "model": None,
           "builder_model": builder.group(2) if builder else None, "same_model": False, "unknown_independence": False,
           "no_qa_by": False, "stale": False, "older_than_change": False, "created_at": None}
    if not reports:
        return out
    by, verdict, seen = QA_BY_RE.search(text), VERDICT_RE.search(text), REVIEWED_RE.search(text)
    out.update(state=verdict.group(1).lower() if verdict else "missing",   # a report with no verdict counts as missing
               by=by.group(1) if by else None, model=by.group(2) if by else None, no_qa_by=not by,
               created_at=reports[-1].get("created_at"))
    same = same_model(out["model"], out["builder_model"]) if by else None
    out["same_model"] = same is True
    out["unknown_independence"] = bool(by) and same is None
    out["stale"] = bool(seen and head_sha and not head_sha.startswith(seen.group(1).lower()))
    qa_time, change_time = parse_time(out["created_at"]), parse_time(commit_date)
    out["older_than_change"] = bool(qa_time and change_time and qa_time < change_time)
    return out


def check_state(runs, name, cfg=None):
    """pass | fail | running | missing for one check run name. Only `success` passes. `skipped` and `stale` mean it did not run:
    by default (`ignore_skipped_runs`) they are ignored when another run exists (a docs PR re-run), so the newest other run decides.
    Anything else (failure, neutral, cancelled, timed_out, action_required) is not passed."""
    mine = [r for r in runs if r.get("name") == name]
    ignore = (cfg or {}).get("ignore_skipped_runs", True)
    live = [r for r in mine if r.get("conclusion") not in NOT_RUN] if ignore else mine
    if not live:
        return "missing"
    last = max(live, key=lambda r: r.get("id", 0))
    if last.get("status") != "completed":
        return "running"
    if last.get("conclusion") in NOT_RUN:
        return "missing"
    return "pass" if last.get("conclusion") == "success" else "fail"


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
    head_repo, base_repo = ((pr.get(k) or {}).get("repo") or {} for k in ("head", "base"))
    same_repo = bool(head_repo.get("full_name")) and head_repo.get("full_name") == (base_repo.get("full_name") or api.repo)
    qa_comments = [c for c in comments if QA_HEADER_RE.search(c.get("body") or "")
                   and c.get("author_association") in cfg["qa_trusted_associations"]]
    commit_date = None
    if qa_comments:   # +1 call: when the last real change was committed. A merge of the base branch is not a change.
        commits = api.paged(f"/repos/{api.repo}/pulls/{number}/commits")
        dates = [((c.get("commit") or {}).get("committer") or {}).get("date") for c in commits if len(c.get("parents") or []) == 1]
        commit_date = max((d for d in dates if d), default=None, key=parse_time)
    closes = CLOSES_RE.search(body)
    title = pr["title"]
    return {
        "number": number, "url": pr.get("html_url", ""), "title": title, "author": (pr.get("user") or {}).get("login"),
        "kind": kind_of(title, pr["head"].get("ref"), cfg, same_repo), "labels": labels,
        "is_revert": is_revert(title), "mentions": sorted({int(n) for n in re.findall(r"#(\d+)", f"{title}\n{body}")} - {number}),
        "reverts_shas": [x.lower() for x in REVERTS_SHA_RE.findall(body)], "merge_sha": pr.get("merge_commit_sha"),
        "merged": bool(pr.get("merged_at")), "created_at": pr.get("created_at"), "merged_at": pr.get("merged_at"),
        "cycle_minutes": minutes_between(pr.get("created_at"), pr.get("merged_at")),
        "reverted": any(x in cfg["revert_labels"] for x in labels),
        "closes": int(closes.group(1)) if closes else None,
        "outcome": outcome_of(api, int(closes.group(1)), issues) if closes else None,
        "qa": qa_facts(comments, body, sha, cfg, commit_date),
        "checks": {label: check_state(runs, name, cfg) for label, name in cfg["checks"].items()},
        "mutation": mutation_score(runs, cfg),
        "waivers": waivers(labels, [body] + [c.get("body") or "" for c in comments], cfg, file_rows),
        "risky_files": sorted(f for f in files if f.startswith(tuple(cfg["risky_paths"]))),
    }


def gather(api, pr_numbers, cfg):
    """Facts for each PR number, in the given order."""
    issues = {}
    return [pr_facts(api, n, cfg, issues) for n in pr_numbers]
