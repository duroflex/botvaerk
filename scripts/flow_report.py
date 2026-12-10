#!/usr/bin/env python3
"""Weekly flow report: what each role skipped, posted to one pinned issue. Standard library only.

Reads every issue and issue comment of the repository, runs a fixed list of checks per role on the
issues that have passed the check's stage, and posts a markdown report as one comment on the pinned
"Flow report" issue (found by marker, created and pinned if missing; one comment per ISO week,
re-running the same week edits it).

Usage: flow_report.py [--dry-run] [--print]
Environment: GITHUB_REPOSITORY, GITHUB_TOKEN; optional FLOW_REPORT_SINCE (YYYY-MM-DD, only issues
created on or after), FLOW_REPORT_CLOSE_MIN_STAGE (default deliver), STAGE_BOT_OWNERS (who may waive).
"""
import argparse
import datetime
import os
import re
import sys

import json
import urllib.error
import urllib.request

STAGES = ["new", "ready", "build", "validate", "deliver", "operate"]
VERDICT = re.compile(r"^Verdict:\s*(PASS|CONCERNS|FAIL|WAIVED)\b", re.M)
# Bot comment markers (written by scripts/stage_bot.py); such comments never count as a role's artifact.
STUB_MARK = "<!-- botvaerk:gate-stub:validate -->"
META_MARK = "<!-- botvaerk:metadata-flag -->"
GUARD_MARK = "<!-- botvaerk:close-guard -->"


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
            if e.code == 422 and method == "POST":
                return None  # already exists (labels)
            raise

    def paginate(self, path):
        out, page, sep = [], 1, ("&" if "?" in path else "?")
        while True:
            chunk = self._call("GET", f"{path}{sep}per_page=100&page={page}") or []
            out += chunk
            if len(chunk) < 100:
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
        return self._call("POST", f"{self.base}/graphql", {"query": query, "variables": variables or {}})

ISSUE_MARK = "<!-- botvaerk:flow-report-issue -->"
TITLE = "Flow report (weekly, by the flow-report workflow)"
LIST_CAP = 10


def has(pattern, texts):
    rx = re.compile(pattern, re.I | re.M)
    return any(rx.search(t) for t in texts)


def real_gates(comments, owners):
    """Gate comments that count: not bot stubs; WAIVED only from an owner."""
    out = []
    for c in comments:
        b = c.get("body") or ""
        if any(m in b for m in (STUB_MARK, META_MARK, GUARD_MARK)) or "### Gate:" not in b:
            continue
        m = VERDICT.search(b)
        if m and (m.group(1) != "WAIVED" or (c.get("user") or {}).get("login") in owners):
            out.append(m.group(1))
    return out


# (role, what was skipped, first stage it applies from, predicate(issue, texts, gates, ctx) -> True if DONE)
CHECKS = [
    ("Discovery", "Problem & Premise Brief", "ready", lambda i, t, g, c: has(r"premise brief|problem\s*(&|and)\s*premise", t)),
    ("Spec", "spec", "build", lambda i, t, g, c: has(r"^#{1,4}\s*spec\b|^spec:", t)),
    ("Spec", "acceptance criteria", "build", lambda i, t, g, c: has(r"acceptance criteria|^\s*[-*]?\s*AC\d+\b", t)),
    ("Test plan", "test plan", "build", lambda i, t, g, c: has(r"test plan", t)),
    ("Gate owner", "Ready gate comment", "build", lambda i, t, g, c: bool(g)),
    ("Reviewer", "self-check stamp", "validate", lambda i, t, g, c: has(r"self-?check", t)),
    ("QA", "QA report (QA by:)", "validate", lambda i, t, g, c: has(r"QA report|^\s*QA by:", t)),
    ("QA", "Validate gate verdict", "validate", lambda i, t, g, c: any(v in ("PASS", "WAIVED") for v in g)),
    ("Flow manager", "closed below minimum stage without PASS/WAIVED gate", "new",
     lambda i, t, g, c: not (i["state"] == "closed" and i.get("state_reason") not in ("not_planned", "duplicate")
                              and not (stage_of(i) and STAGES.index(stage_of(i)) >= STAGES.index(c["min_stage"]))
                              and not any(v in ("PASS", "WAIVED") for v in g))),
    ("Flow manager", "stage label", "new", lambda i, t, g, c: stage_of(i) is not None),
    ("Metadata", "GitHub Type", "new", lambda i, t, g, c: bool(i.get("type"))),
    ("Metadata", "area: label", "new", lambda i, t, g, c: any(l["name"].startswith("area:") for l in i["labels"])),
    ("Metadata", "assignee", "new", lambda i, t, g, c: bool(i.get("assignees"))),
]


def applies(issue, from_stage):
    """Issue is at or past from_stage; closed issues count as past build (they were worked on)."""
    st = stage_of(issue)
    if from_stage == "new":
        return True
    if st is None:
        return issue["state"] == "closed"
    return STAGES.index(st) >= STAGES.index(from_stage)


def analyse(issues, comments_by_issue, owners, min_stage="deliver"):
    ctx = {"min_stage": min_stage}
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
            if not done(i, texts, real_gates(cs, owners), ctx):
                skipped.append(i["number"])
        rows.append({"role": role, "what": what, "of": pool, "skipped": skipped})
    return rows


def iso_week(today):
    y, w, _ = today.isocalendar()
    return f"{y}-W{w:02d}"


def render(rows, issues, today):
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
    worst = max(rows, key=lambda r: (len(r["skipped"]) / r["of"]) if r["of"] else 0)
    if worst["of"] and worst["skipped"]:
        lines += ["", f"**Biggest gap:** {worst['role']} skipped the {worst['what']} on {len(worst['skipped'])} of {worst['of']} issues. "
                  "The Flow manager files one improvement for it (a script or CI check, not more prose)."]
    else:
        lines += ["", "**No gaps found.**"]
    return "\n".join(lines)


def find_report_issue(api):
    for i in api.paginate("issues?state=open&labels=flow-report"):
        if ISSUE_MARK in (i.get("body") or "") and "pull_request" not in i:
            return i
    return None


def post(api, body, week):
    issue = find_report_issue(api)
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
    n = issue["number"]
    for c in api.paginate(f"issues/{n}/comments"):
        if f"botvaerk:flow-report week={week} " in (c.get("body") or ""):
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
    owners = {o.strip() for o in os.environ.get("STAGE_BOT_OWNERS", repo.split("/")[0]).split(",") if o.strip()}
    min_stage = os.environ.get("FLOW_REPORT_CLOSE_MIN_STAGE", "deliver")
    if min_stage not in STAGES:
        print(f"::error::FLOW_REPORT_CLOSE_MIN_STAGE must be one of {STAGES}")
        return 2
    since = os.environ.get("FLOW_REPORT_SINCE", "")
    api = Api(repo, token, dry_run=a.dry_run)
    issues = [i for i in api.paginate("issues?state=all") if "pull_request" not in i
              and ISSUE_MARK not in (i.get("body") or "") and i["created_at"][:10] >= since]
    by = {}
    for c in api.paginate("issues/comments"):
        by.setdefault(int(c["issue_url"].rsplit("/", 1)[1]), []).append(c)
    rows = analyse(issues, by, owners, min_stage)
    today = datetime.datetime.now(datetime.timezone.utc).date()
    body = render(rows, issues, today)
    if a.show or a.dry_run:
        print(body)
    post(api, body, iso_week(today))
    return 0


if __name__ == "__main__":
    sys.exit(main())
