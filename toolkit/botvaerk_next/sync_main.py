"""After the owner squash-merges base -> main, bring the base branch up to date with main: one normal merge commit.

`next` can never be fast-forwarded to a squash commit, so the bot merges main into the base with the merges API
(a normal, non-forced merge commit). If the base already contains main nothing happens. On a conflict the bot stops,
changes nothing and opens (or comments on) an issue, so a person resolves it by hand. The queue shares the workflow
concurrency group with this action, so it is paused while the sync runs.
"""
import json
import sys

import botvaerk_merge_bot as bot

from . import plan, report
from .common import dispatch, head_sha
from .watch import freeze

ISSUE_TITLE = "next: syncing main into {base} needs a person (merge conflict)"


def conflict_marker(main_sha):
    return f"<!-- next-sync-conflict: {main_sha} -->"


def report_conflict(api, cfg, default, main_sha, detail):
    """Open one issue per base branch, or comment on the one that is still open, but only when `default` moved since the
    latest bot text of the issue (it carries a hidden marker with the sha of main it reported): the watch retries every
    run and must not comment every time. Returns its number."""
    title = ISSUE_TITLE.format(base=cfg["base"])
    body = (f"The bot could not merge {bot.code(default)} ({main_sha[:7]}) into {bot.code(cfg['base'])}: {detail}\n\n"
            f"Nothing was changed. Merge {bot.code(default)} into {bot.code(cfg['base'])} by hand and resolve the conflict. "
            f"The sync retries on every watch run and on the next push to the default branch; this issue gets a new comment "
            f"only when {bot.code(default)} has moved.\n\n{conflict_marker(main_sha)}")
    for issue in api.paged(f"/repos/{api.repo}/issues?state=open"):
        if issue.get("title") == title and "pull_request" not in issue:
            if conflict_marker(main_sha) in report.bot_texts(api, issue)[-1]:   # same main: nothing new to say
                return issue["number"]
            api.request("POST", f"/repos/{api.repo}/issues/{issue['number']}/comments", {"body": body})
            return issue["number"]
    return api.request("POST", f"/repos/{api.repo}/issues", {"title": title, "body": body}).get("number")


def run(api, cfg, dry_run, check_freeze=True):
    if check_freeze and (frozen := freeze(api, cfg)):   # never move a head that is red or not yet verified
        return {"branch": cfg["base"], "decision": "wait", "reasons": [frozen["reason"]]}
    default = api.get(f"/repos/{api.repo}")["default_branch"]
    main_sha = head_sha(api, default)
    cmp = api.get(f"/repos/{api.repo}/compare/{cfg['base']}...{main_sha}")
    action = plan.sync_decision(cmp.get("status"))
    row = {"branch": cfg["base"], "from": main_sha, "decision": action, "reasons": []}
    if action == "report":
        row["reasons"] = [f"unexpected compare status {cmp.get('status')!r} for {cfg['base']}...{default}; nothing was changed"]
    elif action == "merge" and not dry_run:
        try:
            api.request("POST", f"/repos/{api.repo}/merges", {
                "base": cfg["base"], "head": main_sha, "commit_message": f"Merge {default} into {cfg['base']}"})
        except bot.ApiError as e:
            if e.status != 409:
                raise
            row["decision"] = "conflict"
            row["reasons"] = [f"{default} conflicts with {cfg['base']}; nothing was changed"]
            row["issue"] = report_conflict(api, cfg, default, main_sha, str(e))
        else:   # a merge made with the Actions token starts no run: check the new head like every other head
            try:
                dispatch(api, cfg, cfg["base"])
            except bot.ApiError as e:
                print(f"warning: synced, but dispatching the checks on {cfg['base']} failed: {bot.code(e)}", file=sys.stderr)
    return row


def main(api, cfg, dry_run):
    try:
        row = run(api, cfg, dry_run)
    except Exception as e:
        print(f"error: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    print(json.dumps(row))
    return 1 if row["decision"] in ("report", "conflict") else 0
