"""After the owner merges base -> main, move the base branch to main in one fast-forward.

Never forced: the ref update is refused by GitHub unless the base branch is an ancestor of main. If it is not (the
release PR was squashed, or the base branch got new merges meanwhile), the bot reports and changes nothing.
"""
import json
import sys

from . import plan
from .common import head_sha


def run(api, cfg, dry_run):
    default = api.get(f"/repos/{api.repo}")["default_branch"]
    main_sha = head_sha(api, default)
    cmp = api.get(f"/repos/{api.repo}/compare/{cfg['base']}...{main_sha}")
    action = plan.ff_decision(cmp.get("status"))
    row = {"branch": cfg["base"], "to": main_sha, "decision": action, "reasons": []}
    if action == "report":
        row["reasons"] = [f"{cfg['base']} is {cmp.get('status')} relative to {default}, so it cannot be fast-forwarded; "
                          "merge the release PR with a merge commit (not squash) and do it before new PRs land, "
                          "or bring the branches together by hand. Nothing was changed."]
    elif action == "ff" and not dry_run:
        api.request("PATCH", f"/repos/{api.repo}/git/refs/heads/{cfg['base']}", {"sha": main_sha, "force": False})
    return row

def main(api, cfg, dry_run):
    try:
        row = run(api, cfg, dry_run)
    except Exception as e:
        print(f"error: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    print(json.dumps(row))
    return 1 if row["decision"] == "report" else 0
