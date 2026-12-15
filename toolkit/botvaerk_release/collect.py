"""Facts about landed PRs, read-only. Cost: 4 GETs per PR (PR, comments, files, check runs) plus 1 when it has a trusted QA report (the PR commit list, first 250 commits), plus 2 per distinct closed issue."""
import re
from datetime import datetime, timedelta

from botvaerk_checks.lib.gates import OVERALL
from botvaerk_gate.gh_rest import ApiError

CLOSES_RE = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)", re.I)
TYPE_RE = re.compile(r"^(\w+)(?:\([^)]*\))?!?:\s*")
BUILT_RE = re.compile(r"^Built by:\s*(.+?)\s*\|\s*(.+?)\s*$", re.I | re.M)
QA_BY_RE = re.compile(r"^QA by:\s*(.+?)\s*\|\s*(.+?)\s*$", re.I | re.M)
# same shape as the stage gate's OVERALL (bullets, quotes and bold allowed), for `Verdict:` as well as `Overall:` (the plugin QA template)
VERDICT_RE = re.compile(OVERALL.pattern.replace("Overall:", "(?:Overall|Verdict):"), re.I | re.M)
REVIEWED_RE = re.compile(r"^Reviewed head:\s*([0-9a-f]{7,40})", re.I | re.M)
FAMILY_RE = re.compile(r"(fable|opus|sonnet|haiku)", re.I)
VERSION_AFTER_RE = re.compile(r"(?:fable|opus|sonnet|haiku)[\s_-]*v?(\d{1,2}(?:[._-]\d{1,2})?)(?!\d)", re.I)
VERSION_BEFORE_RE = re.compile(r"(?<!\d)(\d{1,2}(?:[._-]\d{1,2})?)[\s_-]*(?:fable|opus|sonnet|haiku)", re.I)
PUSH_GRACE = timedelta(minutes=2)   # a check run can start a little after the push (runner queue), so QA posted just before it is fine
QA_HEADER_RE = re.compile(r"\A\s*(?:[^\s#][^\n]{0,39}\n\s*)?### QA report\b", re.I)  # same rule as gates.is_qa_report
REVERTS_SHA_RE = re.compile(r"this reverts commit\s+([0-9a-f]{7,40})", re.I)
HEX_RE = re.compile(r"(?<![0-9a-z])[0-9a-f]{7,40}(?![0-9a-z])", re.I)   # a (short) commit SHA written anywhere in text
VERDICT_WORD_RE = re.compile(r"^(PASS|FAIL)(?=$|[\s(,.;:/-])")
REVERTS_PR_RE = re.compile(r"\b(?:this\s+)?reverts\s+#(\d+)", re.I)
REVERT_TITLE_RE = re.compile(r'^revert\s+"(.+)"\s*$', re.I)
SPLIT_RE = re.compile(r"\s*(?:[/,+&;]|\band\b)\s*", re.I)
# only `success` passes; these are "did not run" (stale never produced a result), everything else that is not success is a failure
NOT_RUN = ("skipped", "stale")


def minutes_between(start, end):
    try:
        a, b = (datetime.fromisoformat(s.replace("Z", "+00:00")) for s in (start, end))
    except (AttributeError, ValueError):
        return None
    return (b - a).total_seconds() / 60


def is_sync(head_ref, same_repo, cfg):
    """A sync is only a PR from this same repo whose head branch is the default branch (not a fork's `main`, and never by title)."""
    return bool(same_repo and head_ref in cfg["sync_head_branches"])


def kind_of(title, branch, cfg, same_repo=True):
    """sync | chore | fix | security | feature | other, from the sync rule, the conventional-commit prefix, or the branch type.
    Only the configured feature types are features; an unknown or missing type is `other` (listed as "Other changes", never silently a feature)."""
    if is_sync(branch, same_repo, cfg):
        return "sync"
    m = TYPE_RE.match(title) or re.match(r"claude/(\w+?)-", branch or "")
    typ = m.group(1).lower() if m else ""
    for kind, types in (("chore", cfg["chore_types"]), ("fix", ["fix"]), ("security", cfg["security_types"]), ("feature", cfg["feature_types"])):
        if typ in types:
            return kind
    return "other"


def model_id(text):
    """(family, version) of a model string: 'claude-opus-5-5' and 'Opus 5.5' both give ('opus', '5.5'). Family None if unknown."""
    text = text or ""
    fam = FAMILY_RE.search(text)
    if not fam:
        return None, None
    ver = VERSION_AFTER_RE.search(text) or VERSION_BEFORE_RE.search(text)
    return fam.group(1).lower(), re.sub(r"[_-]", ".", ver.group(1)) if ver else None


def model_ids(text):
    """All (family, version) named in a line such as 'Sonnet 5.5 / Opus 5.5'. Empty if no family is known."""
    return [i for i in (model_id(part) for part in SPLIT_RE.split(text or "")) if i[0]]


def same_model(a, b):
    """True if some model of a and some model of b have the same family and equal or missing versions; None if either names no known family."""
    ids_a, ids_b = model_ids(a), model_ids(b)
    if not ids_a or not ids_b:
        return None
    return any(fa == fb and (va == vb or va is None or vb is None) for fa, va in ids_a for fb, vb in ids_b)


def parse_time(text):
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None


def verdict_of(text):
    """PASS, FAIL, or None (no `Verdict:`/`Overall:` line, something else such as the template placeholder or CONCERNS, or several
    lines that disagree). The verdict word comes first on the line: `PASS (2 minor)` and `PASS with minors` are PASS."""
    words = set()
    for line in VERDICT_RE.findall(text):
        m = VERDICT_WORD_RE.match(re.sub(r"[*`_\s]+", " ", line).strip().upper())
        words.add(m.group(1) if m else None)
    return words.pop() if len(words) == 1 else None


def shas_of(commit):
    return [p.get("sha") or "" for p in commit.get("parents") or []]


def qa_is_stale(seen, head_sha, commits):
    """True if the QA names a head that differs from the PR head and the PR has a change QA did not see. Dates play no part.
    The commits QA saw are those reachable from the reviewed commit inside the PR commit list. Any one-parent commit (or a
    parentless one) that is not among them is new, so QA is stale. A two-parent commit is a base merge, ignored, when one of
    its parents is outside the list (it came from the base); when both parents are in the list, what it merged in is walked
    like any other commit. A reviewed commit that is not in the list (for example past the 250 cap) cannot be confirmed: stale."""
    if head_sha.startswith(seen):
        return False
    by_sha = {c.get("sha"): c for c in commits}
    reviewed = next((sha for sha in by_sha if sha and sha.startswith(seen)), None)
    if reviewed is None:
        return True
    seen_set, todo = set(), [reviewed]
    while todo:
        sha = todo.pop()
        if sha in seen_set or sha not in by_sha:
            continue
        seen_set.add(sha)
        todo += shas_of(by_sha[sha])
    return any(sha not in seen_set and len(shas_of(c)) < 2 for sha, c in by_sha.items())


def c_date(commit):
    return ((commit.get("commit") or {}).get("committer") or {}).get("date")


def qa_older_than_change(qa_time, head_sha, commits, runs):
    """No `Reviewed head:` line: QA is older than the newest one-parent commit, or older than the first check run of a head (by more than 2 minutes: runners queue)
    that is itself a one-parent commit (a proxy for when it was pushed; the commit date is only when it was made)."""
    if not qa_time:
        return False
    real = [t for c in commits if len(c.get("parents") or []) == 1 and (t := parse_time(c_date(c)))]
    if real and qa_time < max(real):
        return True
    head = next((c for c in commits if c.get("sha") == head_sha), commits[-1] if commits else None)
    started = [t for r in runs if (t := parse_time(r.get("started_at")))]
    return bool(head and len(head.get("parents") or []) == 1 and started and qa_time + PUSH_GRACE < min(started))


def qa_facts(comments, body, head_sha, cfg, commits=(), runs=()):
    """The newest `### QA report` comment from a trusted author: verdict, models, independence, freshness.
    The builder model comes from the PR body `Built by:`, else from the QA comment."""
    mine = [c for c in comments if QA_HEADER_RE.search(c.get("body") or "")]
    reports = [c for c in mine if c.get("author_association") in cfg["qa_trusted_associations"]]
    text = reports[-1]["body"] if reports else ""
    builder = BUILT_RE.search(body or "") or BUILT_RE.search(text)
    out = {"state": "missing", "untrusted_only": bool(mine and not reports), "by": None, "model": None,
           "builder_model": builder.group(2) if builder else None, "same_model": False, "unknown_independence": False,
           "no_qa_by": False, "no_reviewed_head": False, "stale": False, "older_than_change": False, "created_at": None}
    if not reports:
        return out
    by, verdict, seen = QA_BY_RE.search(text), verdict_of(text), REVIEWED_RE.search(text)
    out.update(state=verdict.lower() if verdict else "noverdict",   # a report with no usable verdict line
               by=by.group(1) if by else None, model=by.group(2) if by else None, no_qa_by=not by,
               created_at=reports[-1].get("created_at"))
    same = same_model(out["model"], out["builder_model"]) if by else None
    out["same_model"] = same is True
    out["unknown_independence"] = bool(by) and same is None
    out["no_reviewed_head"] = not seen
    if seen:
        out["stale"] = bool(head_sha) and qa_is_stale(seen.group(1).lower(), head_sha, list(commits))
    else:
        out["older_than_change"] = qa_older_than_change(parse_time(out["created_at"]), head_sha, list(commits), runs)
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
    """Looks like a revert: the title has the word "revert" in it (Revert "...", docs: revert x, Reverts the ...)."""
    return "revert" in (title or "").lower()


def sha_mentions(*texts):
    """Lower-case hex strings of 7 to 40 characters written in the texts: a revert PR names the merge commit it undoes this way."""
    return sorted({x.lower() for t in texts for x in HEX_RE.findall(t or "") if re.search(r"[a-f]", x, re.I)})


def reverted_title(title):
    """The quoted title of `Revert "<title>"` (without a trailing (#N)), else None."""
    m = REVERT_TITLE_RE.match(title.strip())
    return re.sub(r"\s*\(#\d+\)\s*$", "", m.group(1)).strip() if m else None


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
    commits = []
    if qa_comments:   # +1 call (first 250 commits): freshness of the QA. A merge of the base branch is not a change.
        commits = api.paged(f"/repos/{api.repo}/pulls/{number}/commits")
    closes = CLOSES_RE.search(body)
    title = pr["title"]
    return {
        "number": number, "url": pr.get("html_url", ""), "title": title, "author": (pr.get("user") or {}).get("login"),
        "kind": kind_of(title, pr["head"].get("ref"), cfg, same_repo), "labels": labels,
        "is_revert": is_revert(title), "says_reverts": bool(re.search(r"\brevert", f"{title}\n{body}", re.I)), "reverts_prs": sorted({int(n) for n in REVERTS_PR_RE.findall(body)} - {number}), "reverts_title": reverted_title(title),
        "reverts_shas": sorted({x.lower() for x in REVERTS_SHA_RE.findall(body)} | set(sha_mentions(body, title))), "merge_sha": pr.get("merge_commit_sha"),
        "merged": bool(pr.get("merged_at")), "created_at": pr.get("created_at"), "merged_at": pr.get("merged_at"),
        "cycle_minutes": minutes_between(pr.get("created_at"), pr.get("merged_at")),
        "reverted": any(x in cfg["revert_labels"] for x in labels),
        "closes": int(closes.group(1)) if closes else None,
        "outcome": outcome_of(api, int(closes.group(1)), issues) if closes else None,
        "qa": qa_facts(comments, body, sha, cfg, commits, runs),
        "checks": {label: check_state(runs, name, cfg) for label, name in cfg["checks"].items()},
        "mutation": mutation_score(runs, cfg),
        "waivers": waivers(labels, [body] + [c.get("body") or "" for c in comments], cfg, file_rows),
        "risky_files": sorted(f for f in files if f.startswith(tuple(cfg["risky_paths"]))),
    }


def gather(api, pr_numbers, cfg):
    """Facts for each PR number, in the given order."""
    issues = {}
    return [pr_facts(api, n, cfg, issues) for n in pr_numbers]
