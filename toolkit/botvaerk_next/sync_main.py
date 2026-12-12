"""After the owner squash-merges base -> main, bring the base branch up to date with main: one normal merge commit.

`next` can never be fast-forwarded to a squash commit, so the bot merges main into the base with the merges API
(a normal, non-forced merge commit). If the base already contains main nothing happens. On a conflict the bot stops,
changes nothing and opens (or comments on) an issue, so a person resolves it by hand. The queue shares the workflow
concurrency group with this action, so it is paused while the sync runs.
"""
import base64
import json
import os
import subprocess
import sys

import botvaerk_merge_bot as bot

from . import plan
from .common import dispatch, head_sha
from .watch import freeze

REPO_DIR = ".botvaerk-repo"   # checkout of the calling repository (next-bot.yml), without stored credentials
BOT = ("-c", "user.name=github-actions[bot]", "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com")
ISSUE_TITLE = "next: syncing main into {base} needs a person (merge conflict)"


def report_conflict(api, cfg, default, main_sha, detail):
    """Open one issue per base branch, or comment on the one that is still open. Returns its number."""
    title = ISSUE_TITLE.format(base=cfg["base"])
    body = (f"The bot could not merge {bot.code(default)} ({main_sha[:7]}) into {bot.code(cfg['base'])}: {detail}\n\n"
            f"Nothing was changed. Merge {bot.code(default)} into {bot.code(cfg['base'])} by hand and resolve the conflict. "
            "The next sync retries on the next push to the default branch.")
    for issue in api.paged(f"/repos/{api.repo}/issues?state=open"):
        if issue.get("title") == title and "pull_request" not in issue:
            api.request("POST", f"/repos/{api.repo}/issues/{issue['number']}/comments", {"body": body})
            return issue["number"]
    return api.request("POST", f"/repos/{api.repo}/issues", {"title": title, "body": body}).get("number")


def local_merge(api, base, default, main_sha):
    """Rename-aware fallback for a 409 of the merges API (it does not follow renames): merge main into base with
    git in the checkout. Returns "merged" (pushed), "conflict" (git could not merge) or "moved" (the push was
    rejected because base moved; retry later). The token is given to fetch and push only, by environment variables
    (never on the command line, never stored in the checkout). Plain push, never forced."""
    d = os.environ.get("BOTVAERK_REPO_DIR", REPO_DIR)
    auth = base64.b64encode(f"x-access-token:{os.environ['GITHUB_TOKEN']}".encode()).decode()
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_COUNT": "1",
           "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader", "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {auth}"}
    plain = {k: v for k, v in env.items() if not k.startswith("GIT_CONFIG_")}

    def git(*args, token=False, check=True):
        r = subprocess.run(["git", "-C", d, "-c", "core.hooksPath=/dev/null", *BOT, *args], env=env if token else plain,
                           capture_output=True, text=True)
        if check and r.returncode:
            raise RuntimeError(f"git {args[0]} failed: {bot.code(r.stderr.strip()[:300])}")
        return r

    git("fetch", "--no-tags", "origin", f"+refs/heads/{base}:refs/remotes/origin/{base}", main_sha, token=True)
    git("checkout", "--detach", f"refs/remotes/origin/{base}")
    if git("merge", "--no-ff", "-m", f"Merge {default} into {base}", main_sha, check=False).returncode:
        git("merge", "--abort", check=False)
        return "conflict"
    push = git("push", "origin", f"HEAD:refs/heads/{base}", token=True, check=False)
    if not push.returncode:
        return "merged"
    if any(m in push.stderr for m in ("[rejected]", "fetch first", "non-fast-forward")):
        return "moved"
    raise RuntimeError(f"git push failed: {bot.code(push.stderr.strip()[:300])}")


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
            outcome = "merged"
        except bot.ApiError as e:
            if e.status != 409:
                raise
            api_error = str(e)   # the merges API does not follow renames: ask git before calling it a conflict
            outcome = cfg.get("local_merge", local_merge)(api, cfg["base"], default, main_sha)
        if outcome == "conflict":
            row["decision"] = "conflict"
            row["reasons"] = [f"{default} conflicts with {cfg['base']}; nothing was changed"]
            row["issue"] = report_conflict(api, cfg, default, main_sha, api_error)
        elif outcome == "moved":   # someone moved base meanwhile: not a conflict, the next run compares again
            row["decision"] = "moved"
            row["reasons"] = [f"{cfg['base']} moved while {default} was merged into it; nothing was changed, retry later"]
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
