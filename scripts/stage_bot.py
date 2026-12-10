#!/usr/bin/env python3
"""Stage bot: keeps issue stage, gates and metadata honest. Standard library only.

Events (GITHUB_EVENT_NAME + GITHUB_EVENT_PATH), or `--issue N` to reconcile one issue by hand:
  pull_request closed+merged  -> each issue it closes ("Closes #N") moves to stage:validate and gets
                                 one gate stub comment (Verdict: PENDING). Never moves an issue back
                                 from deliver/operate.
  issues closed               -> closing below the minimum stage (default deliver) needs a PASS or
                                 WAIVED gate comment, or an owner-set `gate:waived` label, or state
                                 reason "not planned"/duplicate. Otherwise the bot reopens it and says why.
  issues opened/reopened      -> metadata check.
  Every path also checks metadata: GitHub Type, an `area:` label, an assignee. One comment lists
  what is missing (edited in place when the list changes).

Environment: GITHUB_REPOSITORY, GITHUB_TOKEN, optional STAGE_BOT_OWNERS (comma list of logins allowed
to waive; default: repository owner), STAGE_BOT_CLOSE_MIN_STAGE (default deliver).
Exit 0 always on handled events (the bot acts, it does not fail the build); 2 on bad input.
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from botvaerk_gh import Api  # noqa: E402

STAGES = ["new", "ready", "build", "validate", "deliver", "operate"]
CLOSE = re.compile(r"\b(?:close[sd]?|fix(?:es|ed)?|resolve[sd]?):?\s+#(\d+)", re.I)
VERDICT = re.compile(r"^Verdict:\s*(PASS|CONCERNS|FAIL|WAIVED)\b", re.M)
STUB_MARK = "<!-- botvaerk:gate-stub:validate -->"
META_MARK = "<!-- botvaerk:metadata-flag -->"
GUARD_MARK = "<!-- botvaerk:close-guard -->"


def closed_issues(body):
    return sorted({int(n) for n in CLOSE.findall(body or "")})


def stage_of(issue):
    found = [l["name"][6:] for l in issue.get("labels", []) if l["name"].startswith("stage:")]
    known = [s for s in found if s in STAGES]
    return max(known, key=STAGES.index) if known else None


def missing_metadata(issue):
    out = []
    if not issue.get("type"):
        out.append("GitHub Type (Feature, Bug or Task)")
    if not any(l["name"].startswith("area:") for l in issue.get("labels", [])):
        out.append("an `area:` label")
    if not issue.get("assignees"):
        out.append("an assignee")
    return out


def has_pass_gate(comments, owners):
    """True when a real gate comment says PASS, or WAIVED by an owner. Stubs never count."""
    for c in comments:
        body = c.get("body") or ""
        if STUB_MARK in body or META_MARK in body or GUARD_MARK in body:
            continue
        m = VERDICT.search(body)
        if not m or "### Gate:" not in body:
            continue
        if m.group(1) == "PASS":
            return True
        if m.group(1) == "WAIVED" and (c.get("user") or {}).get("login") in owners:
            return True
    return False


def owner_waived(api, n, owners):
    for e in api.paginate(f"issues/{n}/events"):
        if e.get("event") == "labeled" and (e.get("label") or {}).get("name") == "gate:waived" \
                and (e.get("actor") or {}).get("login") in owners:
            return True
    return False


def find_comment(comments, marker):
    return next((c for c in comments if marker in (c.get("body") or "")), None)


def ensure_label(api, name, color="ededed"):
    api.post("labels", {"name": name, "color": color})  # 422 (exists) is swallowed


def gate_stub(n, pr_number, sha):
    return f"""{STUB_MARK}
### Gate: Build → Validate  (#{n})
Verdict: PENDING (stub opened by the stage bot; it is not a gate result)
Merged: #{pr_number} ({sha[:7]})
Checked by: <QA hat: a separate agent or thread from the developer, other model if there is one>  (author was: <hat>)
- [ ] QA ran independently of the developer (QA by: <thread | model>)
- [ ] a verdict per acceptance criterion, with observed run output pasted as evidence
- [ ] bugs filed (each with a failing test)
- [ ] regression checks pass
- [ ] no open FAIL

Post the real gate as a new comment (`Verdict: PASS | CONCERNS | FAIL | WAIVED`). Do not edit this one."""


def check_metadata(api, issue):
    miss = missing_metadata(issue)
    if not miss:
        return
    n = issue["number"]
    text = f"{META_MARK}\nStage bot: this issue is missing " + ", ".join(miss) + \
        ". Set them so the flow report and the gates can find it."
    existing = find_comment(api.paginate(f"issues/{n}/comments"), META_MARK)
    if existing is None:
        api.post(f"issues/{n}/comments", {"body": text})
    elif existing["body"].strip() != text.strip():
        api.patch(f"issues/comments/{existing['id']}", {"body": text})


def move_to_validate(api, issue, pr_number, sha):
    n = issue["number"]
    stage = stage_of(issue)
    if stage in ("deliver", "operate"):
        return
    if stage != "validate":
        ensure_label(api, "stage:validate", "1d76db")
        for l in issue.get("labels", []):
            if l["name"].startswith("stage:") and l["name"] != "stage:validate":
                api.delete(f"issues/{n}/labels/{l['name'].replace(':', '%3A')}")
        api.post(f"issues/{n}/labels", {"labels": ["stage:validate"]})
    if find_comment(api.paginate(f"issues/{n}/comments"), STUB_MARK) is None:
        api.post(f"issues/{n}/comments", {"body": gate_stub(n, pr_number, sha)})


def guard_close(api, issue, owners, min_stage):
    n = issue["number"]
    if issue.get("state") != "closed" or issue.get("state_reason") in ("not_planned", "duplicate"):
        return
    stage = stage_of(issue)
    if stage is not None and STAGES.index(stage) >= STAGES.index(min_stage):
        return
    if owner_waived(api, n, owners) or has_pass_gate(api.paginate(f"issues/{n}/comments"), owners):
        return
    api.patch(f"issues/{n}", {"state": "open"})
    if find_comment(api.paginate(f"issues/{n}/comments"), GUARD_MARK) is None:
        api.post(f"issues/{n}/comments", {"body": (
            f"{GUARD_MARK}\nStage bot: reopened. This issue closed at `stage:{stage or 'none'}`, below "
            f"`stage:{min_stage}`, with no PASS gate comment and no owner waiver. Post the gate "
            "(`### Gate: ...` with `Verdict: PASS`) or ask the owner to set the `gate:waived` label, then close it.")})


def handle(api, event_name, event, owners, min_stage, default_branch=None):
    action = event.get("action")
    if event_name == "pull_request" and action == "closed":
        pr = event.get("pull_request", {})
        if not pr.get("merged"):
            return
        base = (pr.get("base") or {}).get("ref")
        if default_branch and base != default_branch:
            return
        for n in closed_issues(pr.get("body")):
            issue = api.get(f"issues/{n}")
            if issue.get("pull_request"):
                continue
            move_to_validate(api, issue, pr.get("number"), pr.get("merge_commit_sha") or "0000000")
            check_metadata(api, api.get(f"issues/{n}"))
            guard_close(api, api.get(f"issues/{n}"), owners, min_stage)
    elif event_name == "issues":
        issue = api.get(f"issues/{event['issue']['number']}")
        if action == "closed":
            guard_close(api, issue, owners, min_stage)
        if action in ("opened", "reopened", "closed"):
            check_metadata(api, issue)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--issue", type=int, help="reconcile one issue by hand (metadata + close guard)")
    ap.add_argument("--dry-run", action="store_true", help="print writes instead of sending them")
    a = ap.parse_args(argv)
    repo, token = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
    if not repo or not token:
        print("::error::GITHUB_REPOSITORY and GITHUB_TOKEN are required")
        return 2
    owners = {o.strip() for o in os.environ.get("STAGE_BOT_OWNERS", repo.split("/")[0]).split(",") if o.strip()}
    min_stage = os.environ.get("STAGE_BOT_CLOSE_MIN_STAGE", "deliver")
    if min_stage not in STAGES:
        print(f"::error::STAGE_BOT_CLOSE_MIN_STAGE must be one of {STAGES}")
        return 2
    api = Api(repo, token, dry_run=a.dry_run)
    if a.issue:
        issue = api.get(f"issues/{a.issue}")
        check_metadata(api, issue)
        guard_close(api, issue, owners, min_stage)
        return 0
    name, path = os.environ.get("GITHUB_EVENT_NAME"), os.environ.get("GITHUB_EVENT_PATH")
    if not name or not path:
        print("::error::GITHUB_EVENT_NAME and GITHUB_EVENT_PATH are required (or use --issue N)")
        return 2
    with open(path) as f:
        event = json.load(f)
    handle(api, name, event, owners, min_stage, (event.get("repository") or {}).get("default_branch"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
