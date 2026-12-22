#!/usr/bin/env python3
"""Flow report: what each role skipped (weekly, full) and flow breaches (hourly, on change). Standard library only.

Reads every issue and issue comment of the repository, runs a fixed list of checks per role on the
issues that have passed the check's stage, and posts a markdown report as one comment on the pinned
"Flow report" issue (with the net lines of the week's merged PRs; found by marker, created and pinned if missing; one comment per ISO week,
re-running the same week edits it).

Mode `changes` (env FLOW_REPORT_MODE=changes; default `full`): only the flow metrics and breaches are computed (no role table) and
ONE marker comment on the report issue is edited or created, only when the set of breaches differs from the one last posted
(a hash in the comment); no change posts nothing. Back to no breaches posts one "clear" note.

Usage: flow_report.py [--dry-run] [--print]
Environment: GITHUB_REPOSITORY, GITHUB_TOKEN; FLOW_REPORT_MODE (full|changes); optional FLOW_REPORT_SINCE (YYYY-MM-DD, only issues
created on or after), FLOW_REPORT_CLOSE_MIN_STAGE (default deliver), STAGE_BOT_OWNERS (who may waive).
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request

import learning_ledger

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "toolkit"))  # the flow policy core lives in the toolkit
STAGES = ["new", "ready", "build", "validate", "deliver", "operate"]
VERDICT = re.compile(r"^[*_ ]*Verdict:?[*_ ]*(PASS|CONCERNS|FAIL|WAIVED)[*_ ]*(?:[(—-].*)?$", re.M)
TRUSTED = ("OWNER", "MEMBER", "COLLABORATOR")
# Bot comment markers (written by scripts/stage_bot.py); such comments never count as a role's artifact.
STUB_MARK = "<!-- botvaerk:gate-stub:validate -->"
META_MARK = "<!-- botvaerk:metadata-flag -->"
GUARD_MARK = "<!-- botvaerk:close-guard -->"
FENCE = re.compile(r"```.*?```|~~~.*?~~~", re.S)
HEADER = re.compile(r"^### Gate:\s*([A-Za-z]+)\s*(?:→|->)\s*([A-Za-z]+)", re.M)
BOT_LOGIN = "github-actions[bot]"


def stage_of(issue):
    known = [l["name"][6:] for l in issue.get("labels", []) if l["name"].startswith("stage:") and l["name"][6:] in STAGES]
    return max(known, key=STAGES.index) if known else None


class Api:
    """Tiny GitHub REST client. Self-contained on purpose: this script ships alone."""

    def __init__(self, repo, token, dry_run=False, base="https://api.github.com"):
        self.repo, self.token, self.dry_run, self.base = repo, token, dry_run, base

    def _call(self, method, path, data=None):
        url = path if path.startswith("http") else f"{self.base}/repos/{self.repo}/{path.lstrip('/')}"
        req = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None, method=method, headers={
            "Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "botvaerk-bot"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            if e.code == 422 and method == "POST" and path == "labels":
                return None  # already exists (labels)
            raise

    def paginate(self, path, stop=None):
        """All pages; with stop(item), no further page once an item of the page satisfies it."""
        out, page, sep = [], 1, ("&" if "?" in path else "?")
        while True:
            chunk = self._call("GET", f"{path}{sep}per_page=100&page={page}") or []
            out += chunk
            if len(chunk) < 100 or (stop and any(stop(x) for x in chunk)):
                return out
            page += 1

    def _write(self, method, path, data=None):
        if self.dry_run:
            print(f"DRY-RUN {method} {path}", file=sys.stderr)
            return None
        return self._call(method, path, data)

    def post(self, path, data=None):
        return self._write("POST", path, data)

    def patch(self, path, data=None):
        return self._write("PATCH", path, data)

    def graphql(self, query, variables=None):
        if self.dry_run:
            print("DRY-RUN GRAPHQL pinIssue", file=sys.stderr)
            return None
        res = self._call("POST", f"{self.base}/graphql", {"query": query, "variables": variables or {}})
        if res and res.get("errors"):
            raise RuntimeError(str(res["errors"])[:200])
        return res

ISSUE_MARK = "<!-- botvaerk:flow-report-issue -->"
TITLE = "Flow report (weekly, by the flow-report workflow)"
LIST_CAP = 10


def has(pattern, texts):
    rx = re.compile(pattern, re.I | re.M)
    return any(rx.search(FENCE.sub("", t)) for t in texts)


def gate_events(comments, owners):
    """Real gate comments in order as (to_stage, verdict). Skips bot stubs, code fences, and WAIVED not by an owner."""
    out = []
    for c in comments:
        if c.get("author_association") not in TRUSTED:
            continue  # gates from outsiders never count (public repos)
        raw = c.get("body") or ""
        if any(m in raw for m in (STUB_MARK, META_MARK, GUARD_MARK)):
            continue
        body = FENCE.sub("", raw)
        h, v = HEADER.search(body), VERDICT.search(body)
        if not (h and v) or h.group(2).lower() not in STAGES:
            continue
        if v.group(1) == "WAIVED" and (c.get("user") or {}).get("login", "").lower() not in owners:
            continue
        out.append((h.group(2).lower(), v.group(1)))
    return out


def passed(gates, to_stage):
    """Some gate into to_stage (or later) passed, and the latest gate overall is not a FAIL."""
    ok = any(v in ("PASS", "CONCERNS", "WAIVED") and STAGES.index(t) >= STAGES.index(to_stage) for t, v in gates)
    return ok and gates[-1][1] != "FAIL"


def close_ok(gates, min_stage):
    """The latest gate passed and lets the issue reach at least min_stage."""
    return bool(gates) and gates[-1][1] in ("PASS", "CONCERNS", "WAIVED") and STAGES.index(gates[-1][0]) >= STAGES.index(min_stage)


def heading(name):
    """A heading or a line that starts with the name; a passing mention does not count."""
    return rf"^\s*(?:#{{1,6}}\s*|[-*]\s*)?\**{name}\**\s*[:\n]|^\s*#{{1,6}}\s*{name}\b"


# (role, what was skipped, first stage it applies from, predicate(issue, texts, gates, ctx) -> True if DONE)
CHECKS = [
    ("Discovery", "Problem & Premise Brief", "ready", lambda i, t, g, c: has(heading("(?:problem\\s*(?:&|and)\\s*premise brief|premise brief)"), t)),
    ("Spec", "spec", "build", lambda i, t, g, c: has(heading("spec"), t)),
    ("Spec", "acceptance criteria", "build", lambda i, t, g, c: has(heading("acceptance criteria") + r"|^\s*[-*]?\s*AC\d+\b", t)),
    ("Test plan", "test plan", "build", lambda i, t, g, c: has(heading("test plan"), t)),
    ("Gate owner", "gate into Build (PASS or owner WAIVED)", "build", lambda i, t, g, c: passed(g, "build")),
    ("Reviewer", "`Self-check:` stamp", "validate", lambda i, t, g, c: has(r"^\s*self-?check:", t)),
    ("QA", "QA report (`QA by:` line)", "validate", lambda i, t, g, c: has(r"^\s*QA by:", t)),
    ("QA", "gate into Validate (PASS or owner WAIVED)", "validate", lambda i, t, g, c: passed(g, "validate")),
    ("Flow manager", "closed below minimum stage without a passing latest gate", "new",
     lambda i, t, g, c: not (i["state"] == "closed" and i.get("state_reason") not in ("not_planned", "duplicate")
                              and not (stage_of(i) and STAGES.index(stage_of(i)) >= STAGES.index(c["min_stage"]))
                              and not close_ok(g, c["min_stage"]) and i["number"] not in c["waived"])),
    ("Flow manager", "stage label", "new", lambda i, t, g, c: stage_of(i) is not None),
    ("Metadata", "GitHub Type", "new", lambda i, t, g, c: bool(i.get("type"))),
    ("Metadata", "area: label", "new", lambda i, t, g, c: any(l["name"].startswith("area:") for l in i["labels"])),
    ("Metadata", "assignee", "new", lambda i, t, g, c: bool(i.get("assignees"))),
]


def applies(issue, from_stage):
    """Issue is at or past from_stage. Issues closed as done count as due up to Validate: they were worked on,
    whatever their label says (that is the gap this report exists to show)."""
    if from_stage == "new":
        return True
    if issue["state"] == "closed" and issue.get("state_reason") not in ("not_planned", "duplicate") \
            and STAGES.index(from_stage) <= STAGES.index("validate"):
        return True
    st = stage_of(issue)
    return st is not None and STAGES.index(st) >= STAGES.index(from_stage)


def analyse(issues, comments_by_issue, owners, min_stage="deliver", waived=()):
    ctx = {"min_stage": min_stage, "waived": set(waived)}
    rows = []
    for role, what, frm, done in CHECKS:
        pool, skipped = 0, []
        for i in issues:
            if not applies(i, frm):
                continue
            cs = comments_by_issue.get(i["number"], [])
            texts = [i.get("body") or ""] + [c.get("body") or "" for c in cs
                                              if not any(m in (c.get("body") or "") for m in (STUB_MARK, META_MARK, GUARD_MARK))]
            pool += 1
            if not done(i, texts, gate_events(cs, owners), ctx):
                skipped.append(i["number"])
        rows.append({"role": role, "what": what, "of": pool, "skipped": skipped})
    return rows


def iso_week(today):
    y, w, _ = today.isocalendar()
    return f"{y}-W{w:02d}"


def net_lines(prs):
    """(added, removed, count) over PR dicts with additions and deletions. Net = added - removed."""
    return sum(p.get("additions") or 0 for p in prs), sum(p.get("deletions") or 0 for p in prs), len(prs)


def merged_prs(api, now):
    """Pull requests merged in the rolling 7 days (7 x 24 hours) before `now`, a UTC datetime, with their
    additions and deletions (one call each). Best effort: an HTTP or network error returns None (no net-lines line)."""
    since = (now - datetime.timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        # A PR is never merged after it was last updated, so nothing updated at or before `since` has a later merge,
        # and the list is sorted by update time, so no later page has one either.
        listed = api.paginate("pulls?state=closed&sort=updated&direction=desc", stop=lambda p: (p.get("updated_at") or "") <= since)
        return [api._call("GET", f"pulls/{p['number']}") for p in listed if (p.get("merged_at") or "") > since]
    except (urllib.error.URLError, TimeoutError) as e:  # HTTPError is a URLError
        print(f"::warning::net lines left out of the flow report: {getattr(e, 'code', None) or e}")
        return None


def stage_owners(repo):
    """Who may waive and whom work can wait on: STAGE_BOT_OWNERS, else the repo owner (lower case)."""
    return {o.strip().lower() for o in os.environ.get("STAGE_BOT_OWNERS", repo.split("/")[0]).split(",") if o.strip()}


def flow_data(api, now):
    """(metrics, findings, rendered lines) of the flow policies (toolkit `lib/flow.py`, policy in the `flow` skill), or None when
    they cannot be built (toolkit not next to this script, API error). The numbers come from the profile section 'Flow policy'."""
    try:
        from botvaerk_checks.config import Profile
        from botvaerk_checks.lib import flow
        try:
            import base64
            text = base64.b64decode(api._call("GET", "contents/.botvaerk/profile.md")["content"]).decode("utf-8", "replace")
        except urllib.error.HTTPError:
            text = ""
        policy = flow.policy_from_profile(Profile(text))
        env_class = os.environ.get("FLOW_DEFAULT_CLASS", "").strip()
        policy["default_class"] = env_class if env_class in flow.CLASSES else "standard"
        owners = sorted(stage_owners(os.environ.get("GITHUB_REPOSITORY", "")))
        data = flow.fetch(api.paginate, lambda p: api._call("GET", p), now, policy["size_cap"], owners)
        m = flow.metrics(data["items"], now, policy, data["runner_queue"], data["prs"], data["waiting"], data.get("queue_waits"))
        found = flow.findings(data["items"], m)
        return m, found, flow.render(m, data["items"], found)
    except (ImportError, urllib.error.URLError, TimeoutError) as e:
        print(f"::warning::flow metrics left out of the flow report: {getattr(e, 'code', None) or e}")
        return None


def flow_section(api, now):
    d = flow_data(api, now)
    return d[2] if d else None


def flow_defang(text):
    from botvaerk_checks.lib import flow
    return flow.defang(text)


CHANGES_MARK = "<!-- botvaerk:flow-changes"
CLEAR = "clear"


def breach_keys(found, m):
    """The breaches as a sorted list of stable strings. Ages and dates are dropped so a growing age is not a change;
    a new item, a new kind of breach or a different WIP count is. Work waiting on the owner for over 2 hours is one finding per item, so it needs no key of its own."""
    keys = {re.sub(r"is \d+ days old, over its \d+ days", "is over its target age", f) for f in found}
    return sorted(keys)


def decide(keys, last):
    """(action, new_state) from the breach keys and the state last posted (None: nothing posted yet, else a hash or CLEAR).
    action is 'post' (breaches differ from the last posted set), 'clear' (recovery, once) or None (post nothing)."""
    state = hashlib.sha256("\n".join(keys).encode()).hexdigest()[:12] if keys else CLEAR
    if state == last or (last is None and not keys):
        return None, last
    return ("post" if keys else "clear"), state


def changes_body(keys, state, m):
    keys = [flow_defang(k) for k in keys]
    head = f"{CHANGES_MARK} state={state} -->"
    if not keys:
        return f"{head}\n## Flow: clear\n\nNo flow breaches now (WIP in Build {m['wip_build']}/{m['wip_cap']})."
    return (f"{head}\n## Flow: {len(keys)} breach{'es' if len(keys) != 1 else ''}\n\n" + "\n".join(f"- {k}" for k in keys)
            + f"\n\nWIP in Build {m['wip_build']}/{m['wip_cap']}. Hourly check, posts only when this list changes; the Monday report has the full numbers.")


def find_changes_comment(api, n):
    """The bot-written changes comment on report issue n, or None. One scan of the comments."""
    for c in api.paginate(f"issues/{n}/comments"):
        if (c.get("body") or "").startswith(CHANGES_MARK) and (c.get("user") or {}).get("login") == BOT_LOGIN:
            return c
    return None


_SCAN = object()


def post_changes(api, body, state, found=_SCAN):
    """Edit the one bot-written changes comment on the report issue, or create it. `found`: the comment already located."""
    n = report_issue(api)
    if n is None:
        return None
    c = find_changes_comment(api, n) if found is _SCAN else found
    if c:
        api.patch(f"issues/comments/{c['id']}", {"body": body})
        return n
    api.post(f"issues/{n}/comments", {"body": body})
    return n


def state_of(comment):
    mt = re.match(re.escape(CHANGES_MARK) + r" state=(\w+) -->", (comment or {}).get("body") or "")
    return mt.group(1) if mt else None


def last_state(api, n):
    return state_of(find_changes_comment(api, n))


def run_changes(api, now):
    """One hourly check. Returns 0 (also when nothing is posted)."""
    d = flow_data(api, now)
    if d is None:
        return 0  # warning printed; the next hour tries again
    m, found, _ = d
    keys = breach_keys(found, m)
    issue = find_report_issue(api)
    found_c = find_changes_comment(api, issue["number"]) if issue else None
    action, state = decide(keys, state_of(found_c))
    if action is None:
        print("flow changes: no change, nothing posted")
        return 0
    post_changes(api, changes_body(keys, state, m), state, found_c)
    print(f"flow changes: {action}")
    return 0


def render(rows, issues, today, prs=None, flow=None, misses=None):
    week = iso_week(today)
    by_stage = {}
    for i in issues:
        k = stage_of(i) or "none"
        by_stage.setdefault(k, [0, 0])
        by_stage[k][0 if i["state"] == "open" else 1] += 1
    lines = [f"<!-- botvaerk:flow-report week={week} -->", f"## Flow report {week}", "",
             f"{len(issues)} issues read. Skips are counted over the issues that reached the stage where the role's artifact is due.", "",
             "| Role | Skipped artifact | Skipped | Of | Issues |", "|---|---|---|---|---|"]
    for r in rows:
        shown = ", ".join(f"#{n}" for n in sorted(r["skipped"])[:LIST_CAP])
        if len(r["skipped"]) > LIST_CAP:
            shown += f" +{len(r['skipped']) - LIST_CAP} more"
        lines.append(f"| {r['role']} | {r['what']} | {len(r['skipped'])} | {r['of']} | {shown or '-'} |")
    lines += ["", "Issues per stage (open / closed): " + ", ".join(
        f"{k} {v[0]}/{v[1]}" for k, v in sorted(by_stage.items(), key=lambda kv: (STAGES + ['none']).index(kv[0])))]
    if prs is not None:
        a, d, n = net_lines(prs)
        lines += ["", f"Net lines of the {n} PRs merged in the last 7 days: **{a - d:+d}** ({a} added, {d} removed). "
                  "Deleting what a change makes obsolete is the default (`clean-code.md`); a week that only adds is worth a look."]
    if flow:
        lines += [""] + flow
    if misses:
        lines += ["", "Learning (ADR 0165): " + misses]
    worst = max(rows, key=lambda r: (len(r["skipped"]) / r["of"]) if r["of"] else 0)
    if worst["of"] and worst["skipped"]:
        lines += ["", f"**Biggest gap:** {worst['role']} skipped the {worst['what']} on {len(worst['skipped'])} of {worst['of']} issues. "
                  "The Flow manager files one improvement for it (a script or CI check, not more prose)."]
    else:
        lines += ["", "**No gaps found.**"]
    return "\n".join(lines)


def waiver_by_owner(events, owners):
    """The latest gate:waived label event is a `labeled` by an owner."""
    last = [e for e in events if (e.get("label") or {}).get("name") == "gate:waived" and e.get("event") in ("labeled", "unlabeled")]
    return bool(last) and last[-1]["event"] == "labeled" and (last[-1].get("actor") or {}).get("login", "").lower() in owners


def find_report_issue(api):
    for i in api.paginate("issues?state=all&labels=flow-report"):
        if ISSUE_MARK in (i.get("body") or "") and "pull_request" not in i:
            return i
    return None


def report_issue(api):
    """Number of the pinned report issue: found by marker, reopened, or created and pinned."""
    issue = find_report_issue(api)
    if issue is not None and issue.get("state") == "closed":
        api.patch(f"issues/{issue['number']}", {"state": "open"})
    if issue is None:
        api.post("labels", {"name": "flow-report", "color": "c5def5"})
        issue = api.post("issues", {"title": TITLE, "labels": ["flow-report"],
                                    "body": f"{ISSUE_MARK}\nOne comment per week: what each role skipped. Written by `scripts/flow_report.py`; do not edit the comments."})
        if issue and issue.get("node_id"):
            try:
                api.graphql("mutation($id:ID!){pinIssue(input:{issueId:$id}){issue{number}}}", {"id": issue["node_id"]})
            except Exception as e:  # pinning is best effort (limit of 3 pinned issues)
                print(f"::warning::could not pin the flow report issue: {e}")
        if not issue:
            return None
    return issue["number"]


def post(api, body, week):
    n = report_issue(api)
    if n is None:
        return None
    for c in api.paginate(f"issues/{n}/comments"):
        if f"botvaerk:flow-report week={week} " in (c.get("body") or "") and (c.get("user") or {}).get("login") == BOT_LOGIN:
            api.patch(f"issues/comments/{c['id']}", {"body": body})
            return n
    api.post(f"issues/{n}/comments", {"body": body})
    return n


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--print", action="store_true", dest="show", help="print the report")
    a = ap.parse_args(argv)
    repo, token = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
    if not repo or not token:
        print("::error::GITHUB_REPOSITORY and GITHUB_TOKEN are required")
        return 2
    owners = stage_owners(repo)
    min_stage = os.environ.get("FLOW_REPORT_CLOSE_MIN_STAGE", "deliver")
    if min_stage not in STAGES:
        print(f"::error::FLOW_REPORT_CLOSE_MIN_STAGE must be one of {STAGES}")
        return 2
    since = os.environ.get("FLOW_REPORT_SINCE", "")
    mode = os.environ.get("FLOW_REPORT_MODE", "full") or "full"
    if mode not in ("full", "changes"):
        print("::error::FLOW_REPORT_MODE must be full or changes")
        return 2
    api = Api(repo, token, dry_run=a.dry_run)
    if mode == "changes":
        return run_changes(api, datetime.datetime.now(datetime.timezone.utc))
    issues = [i for i in api.paginate("issues?state=all") if "pull_request" not in i
              and ISSUE_MARK not in (i.get("body") or "") and i["created_at"][:10] >= since]
    by = {}
    for c in api.paginate("issues/comments"):
        by.setdefault(int(c["issue_url"].rsplit("/", 1)[1]), []).append(c)
    waived = {i["number"] for i in issues if i["state"] == "closed" and any(l["name"] == "gate:waived" for l in i["labels"])
              and waiver_by_owner(api.paginate(f"issues/{i['number']}/events"), owners)}
    rows = analyse(issues, by, owners, min_stage, waived)
    now = datetime.datetime.now(datetime.timezone.utc)
    today = now.date()
    body = render(rows, issues, today, merged_prs(api, now), flow_section(api, now),
                  learning_ledger.repeat_rate_line(since=(today - datetime.timedelta(days=7)).isoformat()))
    if a.show or a.dry_run:
        print(body)
    post(api, body, iso_week(today))
    return 0


if __name__ == "__main__":
    sys.exit(main())
