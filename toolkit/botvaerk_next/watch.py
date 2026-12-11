"""Post-merge watch: if the integration branch is red after a merge, re-run once, then revert the last merge.

Reads the required jobs on the head of the base branch (runs the bot dispatched after its merge). Decision logic is in
`plan.watch_decision`. The revert is a normal commit (the tree of the merge commit's first parent) added with a
non-forced ref update, so it fails safe if the branch moved. A merged PR cannot be reopened on GitHub, so the PR gets
a comment with the failure and the label `next:reverted` (configurable) for its owner to pick up.
"""
import base64
import json
import sys

import botvaerk_merge_bot as bot

from . import plan
from .common import commit_state, head_sha


def known_flakes(api, cfg):
    """The flake list is read from the default branch, never from the (possibly red) base branch or a PR."""
    if not cfg["flake_file"]:
        return set()
    default = api.get(f"/repos/{api.repo}")["default_branch"]
    try:
        item = api.get(f"/repos/{api.repo}/contents/{cfg['flake_file']}?ref={default}")
    except bot.ApiError as e:
        if e.status == 404:
            return set()
        raise
    return plan.parse_flakes(base64.b64decode(item.get("content") or "").decode("utf-8", "replace"))


def revert(api, cfg, head, failed):
    """Revert the merge commit at the head of base. Returns (pr number, message) or (None, reason) when it is not safe."""
    commit = api.get(f"/repos/{api.repo}/commits/{head}")
    number, why = plan.revert_target(commit)
    if number is None:
        return None, why
    parent = api.get(f"/repos/{api.repo}/commits/{commit['parents'][0]['sha']}")
    names = ", ".join(bot.code(n) for n in failed) or "the required checks"
    new = api.request("POST", f"/repos/{api.repo}/git/commits", {
        "message": f"Revert \"{commit['commit']['message'].splitlines()[0]}\"\n\nThis reverts {head}: "
                   f"{cfg['base']} was red after the merge ({', '.join(failed) or 'required checks'}).",
        "tree": parent["commit"]["tree"]["sha"], "parents": [head]})
    api.request("PATCH", f"/repos/{api.repo}/git/refs/heads/{cfg['base']}", {"sha": new["sha"], "force": False})
    body = (f"The merge bot reverted this PR on {bot.code(cfg['base'])} because {names} failed on it, also after a "
            f"re-run. The revert is the normal commit `{new['sha'][:7]}`; nothing was force-pushed.\n\n"
            "A merged PR cannot be reopened. Owner: fix the cause, merge the base branch into your branch (revert "
            f"the revert if you reuse the same branch), run the checks and ask for a merge again with `{bot.LABEL}`."
            + bot.FOOTER)
    api.request("POST", f"/repos/{api.repo}/issues/{number}/comments", {"body": body})
    api.request("POST", f"/repos/{api.repo}/issues/{number}/labels", {"labels": [cfg["revert_label"]]})
    return number, ""


def run(api, cfg, dry_run):
    head = head_sha(api, cfg["base"])
    st = commit_state(api, head, cfg["base"], cfg["tested_checks"])
    flakes = known_flakes(api, cfg) if st["state"] == plan.RED else set()
    action = plan.watch_decision(st["state"], st["attempt"], st["failed"], flakes)
    row = {"branch": cfg["base"], "head": head, "decision": action, "reasons": st["reasons"] if action != "ok" else []}
    if dry_run or action in ("ok", "wait", "flake"):
        return row
    if action == "rerun":
        for run_id in st["failed_runs"]:
            api.request("POST", f"/repos/{api.repo}/actions/runs/{run_id}/rerun-failed-jobs")
        return row
    number, why = revert(api, cfg, head, st["failed"])
    if number is None:
        row.update(decision="report", reasons=[why + ", so the bot does not revert; fix it by hand"] + row["reasons"])
    else:
        row["pr"] = number
    return row


def main(api, cfg, dry_run):
    try:
        row = run(api, cfg, dry_run)
    except Exception as e:
        print(f"error: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    print(json.dumps(row))
    return 1 if row["decision"] == "report" else 0
