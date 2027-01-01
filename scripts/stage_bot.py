#!/usr/bin/env python3
"""Stage bot: keeps issue stage, gates and metadata honest. Standard library only.

Events (GITHUB_EVENT_NAME + GITHUB_EVENT_PATH), or `--issue N` to reconcile one issue by hand:
  push to the default branch  -> the merged PR(s) of that commit (GitHub API), then as below
  pull_request closed+merged  -> each issue it closes ("Closes #N") moves to stage:validate and gets
                                 one gate stub comment (Verdict: PENDING). Never moves an issue back
                                 from deliver/operate.
  issues closed               -> closing below the minimum stage (default deliver) needs a PASS or
                                 WAIVED gate comment, or an owner-set `gate:waived` label, or state
                                 reason "not planned"/duplicate. Otherwise the bot reopens it and says why.
                                 A merged PR of this repository into the default branch that says "Closes #N"
                                 counts as the move to stage:validate, unless a FAIL gate was posted after it.
                                 Only text as it stood at the merge counts: a PR body edited after the merge (or whose
                                 edit time cannot be read) is ignored, and the merge commit message has to say it.
  issues opened/reopened      -> metadata check.
  Every path also checks metadata: GitHub Type and an assignee. One comment lists
  what is missing (edited in place when the list changes).

Environment: GITHUB_REPOSITORY, GITHUB_TOKEN, optional STAGE_BOT_OWNERS (comma list of logins allowed
to waive; default: repository owner), STAGE_BOT_CLOSE_MIN_STAGE (default deliver).
Exit 0 when every issue was handled, 1 if one failed (the others are still processed), 2 on bad input.
Trust: the bot only recognises its own marker comments when GitHub's Actions bot wrote them
(STAGE_BOT_LOGIN, default github-actions[bot]); a marker pasted by anyone else is ignored.
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "toolkit"))
from botvaerk_forge import ForgeError, open_forge  # noqa: E402

STAGES = ["new", "ready", "build", "validate", "deliver", "operate"]
CLOSE = re.compile(r"\b(?:close[sd]?|fix(?:es|ed)?|resolve[sd]?):?\s+#(\d+)", re.I)
VERDICT = re.compile(r"^[*_ ]*Verdict:?[*_ ]*(PASS|CONCERNS|FAIL|WAIVED)[*_ ]*(?:[(—-].*)?$", re.M)
TRUSTED = ("OWNER", "MEMBER", "COLLABORATOR")
HEADER = re.compile(r"^### Gate:\s*([A-Za-z]+)\s*(?:→|->)\s*([A-Za-z]+)", re.M)
FENCE = re.compile(r"```.*?```|~~~.*?~~~", re.S)
BOT_LOGIN = os.environ.get("STAGE_BOT_LOGIN", "github-actions[bot]")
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
    if not issue.get("assignees"):
        out.append("an assignee")
    return out


def gate_events(comments, owners):
    """Real gate comments in order as (to_stage, verdict, created_at). Skips bot comments, code fences, and WAIVED not by an owner."""
    out = []
    for c in comments:
        if c.get("author_association") not in TRUSTED:
            continue  # gates from outsiders never count (public repos)
        raw = c.get("body") or ""
        if STUB_MARK in raw or META_MARK in raw or GUARD_MARK in raw:
            continue
        body = FENCE.sub("", raw)
        h, v = HEADER.search(body), VERDICT.search(body)
        if not (h and v) or h.group(2).lower() not in STAGES:
            continue
        if v.group(1) == "WAIVED" and (c.get("user") or {}).get("login", "").lower() not in owners:
            continue
        out.append((h.group(2).lower(), v.group(1), c.get("created_at") or ""))
    return out


def has_pass_gate(comments, owners, min_stage):
    """The LATEST real gate passed (PASS, or WAIVED by an owner) and leads to at least min_stage.
    An earlier gate (Ready to Build) or an old PASS followed by a FAIL does not count."""
    g = gate_events(comments, owners)
    return bool(g) and g[-1][1] in ("PASS", "CONCERNS", "WAIVED") and STAGES.index(g[-1][0]) >= STAGES.index(min_stage)


def failed_after(comments, owners, merged_at):
    """The LATEST real gate is a FAIL posted after `merged_at` (ISO timestamps)."""
    g = gate_events(comments, owners)
    return bool(g) and g[-1][1] == "FAIL" and g[-1][2] > merged_at


def body_unedited_since_merge(forge, pr):
    """True only if GitHub says the PR body was last edited before the merge, or never. Fails closed."""
    try:
        edited = forge.pr_body_edited_at(pr["number"])
        return edited is None or edited <= pr["merged_at"]
    except Exception as e:
        print(f"::warning::cannot tell when PR #{pr['number']} was last edited, so its body does not count: {e.brief() if isinstance(e, ForgeError) else repr(e)}")
        return False


def closes_at_merge(forge, pr, n):
    """The PR closed #n with text as it stood at the merge: the unedited body, or the merge commit message."""
    if n in closed_issues(pr.get("body")) and body_unedited_since_merge(forge, pr):
        return True
    sha = pr.get("merge_commit_sha")
    return bool(sha) and n in closed_issues(forge.get_commit(sha)["commit"]["message"])


def merged_closing_pr(forge, n, default_branch=None):
    """The latest merged PR of this repository into the default branch that closed #n at its merge, or None.
    A close by merge (or by hand) often carries no commit_id, so the timeline is the proof."""
    found = []
    for e in forge.issue_timeline(n):
        src = (e.get("source") or {}).get("issue") or {}
        if (e.get("event") != "cross-referenced" or not (src.get("pull_request") or {}).get("merged_at")
                or (src.get("repository") or {}).get("full_name", "").lower() != forge.repo.lower()):
            continue
        default_branch = default_branch or forge.default_branch()
        pr = forge.get_pr(src["number"])
        if pr["base"]["ref"] == default_branch and closes_at_merge(forge, pr, n):
            found.append(pr)
    return max(found, key=lambda p: p["merged_at"], default=None)


def owner_waived(forge, issue, owners):
    """`gate:waived` is on the issue now, and its latest labeled/unlabeled event is a `labeled` by an owner."""
    if not any(l["name"] == "gate:waived" for l in issue.get("labels", [])):
        return False
    ev = [e for e in forge.issue_events(issue["number"])
          if (e.get("label") or {}).get("name") == "gate:waived" and e.get("event") in ("labeled", "unlabeled")]
    return bool(ev) and ev[-1]["event"] == "labeled" and (ev[-1].get("actor") or {}).get("login", "").lower() in owners


def find_comment(comments, marker):
    """A marker counts only in a comment written by the bot itself, never in one a user pasted."""
    return next((c for c in comments if marker in (c.get("body") or "") and (c.get("user") or {}).get("login") == BOT_LOGIN), None)


def gate_stub(n, pr_number, sha):  # pr_number may be None when found via the closing commit
    return f"""{STUB_MARK}
### Gate: Build → Validate  (#{n})
Verdict: PENDING (stub opened by the stage bot; it is not a gate result)
Merged: {"#" + str(pr_number) + " " if pr_number else ""}({sha[:7]})
Checked by: <QA hat: a separate agent or thread from the developer, other model if there is one>  (author was: <hat>)
- [ ] QA ran independently of the developer (QA by: <thread | model>)
- [ ] a verdict per acceptance criterion, with observed run output pasted as evidence
- [ ] bugs filed (each with a failing test)
- [ ] regression checks pass
- [ ] no open FAIL

Post the real gate as a new comment (`Verdict: PASS | CONCERNS | FAIL | WAIVED`). Do not edit this one."""


def check_metadata(forge, issue):
    miss = missing_metadata(issue)
    n = issue["number"]
    if "pull_request" in issue:
        return
    existing = find_comment(forge.list_comments(n), META_MARK)
    if miss:
        text = f"{META_MARK}\nStage bot: this issue is missing " + ", ".join(miss) + \
            ". Set them so the flow report and the gates can find it."
    elif existing is not None:
        text = f"{META_MARK}\nStage bot: Type and assignee are both set now."
    else:
        return
    if existing is None:
        forge.add_comment(n, text)
    elif existing["body"].strip() != text.strip():
        forge.update_comment(existing["id"], text)


def move_to_validate(forge, issue, pr_number, sha):
    """Idempotent. Returns True if the issue is at validate or later afterwards."""
    n = issue["number"]
    stage = stage_of(issue)
    if stage in ("deliver", "operate"):
        return True
    forge.create_label("stage:validate", "1d76db")
    for l in issue.get("labels", []):
        if l["name"].startswith("stage:") and l["name"] != "stage:validate":
            forge.remove_label(n, l["name"])
    if not any(l["name"] == "stage:validate" for l in issue.get("labels", [])):
        forge.add_labels(n, ["stage:validate"])
    if find_comment(forge.list_comments(n), STUB_MARK) is None:
        forge.add_comment(n, gate_stub(n, pr_number, sha))
    return True


def guard_close(forge, issue, owners, min_stage, default_branch=None):
    n = issue["number"]
    if issue.get("state") != "closed" or issue.get("state_reason") in ("not_planned", "duplicate") or "pull_request" in issue:
        return
    stage = stage_of(issue)
    # Race: a PR merge closes the issue and fires both this event and the PR event. If a merge closed it,
    # do the PR path's move first, so the two jobs never disagree about the stage.
    if (stage is None or STAGES.index(stage) < STAGES.index("validate")):
        closing = [e for e in forge.issue_events(n) if e.get("event") == "closed"]
        if closing and closing[-1].get("commit_id"):
            move_to_validate(forge, issue, None, closing[-1]["commit_id"])
            stage = "validate"
    reached = stage is not None and STAGES.index(stage) >= STAGES.index(min_stage)
    if reached and stage != "validate":
        return
    comments = forge.list_comments(n)
    latest = gate_events(comments, owners)[-1:]
    if reached and not (latest and latest[0][1] == "FAIL"):  # at validate, only a FAIL needs a closer look
        return
    if owner_waived(forge, issue, owners) or has_pass_gate(comments, owners, min_stage):
        return
    pr = merged_closing_pr(forge, n, default_branch)
    if pr is None:
        if reached:
            return
    elif not failed_after(comments, owners, pr["merged_at"]):
        if stage is None or STAGES.index(stage) < STAGES.index("validate"):
            move_to_validate(forge, issue, pr["number"], pr.get("merge_commit_sha") or "0000000")
            stage = "validate"
        if STAGES.index(stage) >= STAGES.index(min_stage):
            return
    forge.reopen_issue(n)
    if find_comment(forge.list_comments(n), GUARD_MARK) is None:
        why = (f"the latest gate comment is FAIL, posted after the merged PR, at `stage:{stage}`" if reached else
               f"it closed at `stage:{stage or 'none'}`, below `stage:{min_stage}`, with no latest gate comment "
               f"that passed into `{min_stage}` or later")
        forge.add_comment(n, (
            f"{GUARD_MARK}\nStage bot: reopened: {why}, and there is no owner waiver. Post a passing gate "
            "(`### Gate: <From> → <To>` with `Verdict: PASS`) "
            "or ask the owner to set the `gate:waived` label, then close it."))


def handle(forge, event_name, event, owners, min_stage, default_branch=None):
    """Returns the number of issues that failed (each failure is reported, the rest still run)."""
    action, failed = event.get("action"), 0
    prs = []
    if event_name == "pull_request" and action == "closed":
        prs = [event.get("pull_request") or {}]
    elif event_name == "push":
        # A push to the default branch carries no PR. Find the merged PR(s) of the pushed commit (pull_request_target,
        # which used to deliver the closed event, is blocked by default in public repos since 2026-12-02).
        sha, ref = event.get("after") or "", event.get("ref") or ""
        if sha and default_branch and ref == f"refs/heads/{default_branch}":
            for p in forge.commit_prs(sha):
                if p.get("merged_at") and (p.get("merge_commit_sha") or sha) == sha:
                    prs.append(dict(p, merged=True))
    for pr in prs:
        if not pr.get("merged"):
            continue
        if default_branch and (pr.get("base") or {}).get("ref") != default_branch:
            continue
        for n in closed_issues(pr.get("body")):
            try:
                issue = forge.get_issue(n)
                if issue.get("pull_request"):
                    continue
                move_to_validate(forge, issue, pr.get("number"), pr.get("merge_commit_sha") or "0000000")
                check_metadata(forge, forge.get_issue(n))
                guard_close(forge, forge.get_issue(n), owners, min_stage, default_branch)
            except Exception as e:  # keep going with the other issues
                failed += 1
                print(f"::error::stage bot failed on #{n}: {e.brief() if isinstance(e, ForgeError) else e}")
    if event_name == "issues" and (event.get("issue") or {}).get("number"):
        issue = forge.get_issue(event["issue"]["number"])
        if action == "closed":
            guard_close(forge, issue, owners, min_stage, default_branch)
        if action in ("opened", "reopened", "closed"):
            check_metadata(forge, forge.get_issue(issue["number"]))
    return failed


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--issue", type=int, help="reconcile one issue by hand (metadata + close guard)")
    ap.add_argument("--dry-run", action="store_true", help="print writes instead of sending them")
    a = ap.parse_args(argv)
    repo, token = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
    if not repo or not token:
        print("::error::GITHUB_REPOSITORY and GITHUB_TOKEN are required")
        return 2
    owners = {o.strip().lower() for o in os.environ.get("STAGE_BOT_OWNERS", repo.split("/")[0]).split(",") if o.strip()}
    min_stage = os.environ.get("STAGE_BOT_CLOSE_MIN_STAGE", "deliver")
    if min_stage not in STAGES:
        print(f"::error::STAGE_BOT_CLOSE_MIN_STAGE must be one of {STAGES}")
        return 2
    forge = open_forge(repo, token, a.dry_run, preview=True)
    if a.issue:
        issue = forge.get_issue(a.issue)
        check_metadata(forge, issue)
        guard_close(forge, issue, owners, min_stage)
        return 0
    name, path = os.environ.get("GITHUB_EVENT_NAME"), os.environ.get("GITHUB_EVENT_PATH")
    if not name or not path:
        print("::error::GITHUB_EVENT_NAME and GITHUB_EVENT_PATH are required (or use --issue N)")
        return 2
    with open(path) as f:
        event = json.load(f)
    failed = handle(forge, name, event, owners, min_stage, (event.get("repository") or {}).get("default_branch"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
