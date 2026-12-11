"""Tested-merge queue: land `merge:ready` PRs on the integration branch only after their merged result passed.

For each group of PRs (oldest first) the bot builds the temporary branch `next-test/<numbers>` = current base + the PR
heads (merge commits, no force push), dispatches the check workflows on it and reads the required jobs. Green: every PR
is merged with its exact head sha. Red: the group is split into halves; a single red PR is refused with a comment.
The label is only a request: every PR goes through `botvaerk_merge_bot.evaluate` (same-repo, not draft, mergeable, no
protected path, the PR-level gate jobs green on its head) when it is queued and again right before it is merged.
"""
import json
import sys

import botvaerk_merge_bot as bot

from . import plan
from .common import commit_state, head_sha

MOVED = "moved"   # the base branch moved while the group was tested: nothing is landed, the next run starts over


def queue(api, cfg, dry_run):
    """(PRs ready to test, oldest first; result rows for the PRs that were refused or are not ready yet)."""
    pr_cfg = {"target_branches": [cfg["base"]], "required_checks": cfg["pr_checks"],
              "protected_paths": cfg["protected_paths"], "accept_dispatch_runs": True, "sleep": cfg["sleep"]}
    listed = [p for p in api.paged(f"/repos/{api.repo}/pulls?state=open&base={cfg['base']}")
              if bot.LABEL in {lb["name"] for lb in p.get("labels") or []}]
    ready, rows = [], []
    for p in plan.queue_order(listed):
        pr = api.get(f"/repos/{api.repo}/pulls/{p['number']}")
        decision, reasons = bot.evaluate(api, pr, pr_cfg)
        if pr.get("_sync_exempt"):   # a sync PR is not a feature PR and is never tested-merged
            decision, reasons = "refuse", ["a main sync PR is not merged by the tested-merge queue"]
        if decision == "refuse" and not dry_run:
            bot.refuse(api, pr, reasons)
        if decision == "merge":
            ready.append(pr)
        else:
            rows.append({"pr": pr["number"], "decision": decision, "reasons": reasons})
    return ready, rows


def dispatch(api, cfg, ref):
    for wf in cfg["check_workflows"]:
        api.request("POST", f"/repos/{api.repo}/actions/workflows/{wf}/dispatches", {"ref": ref})


def test_group(api, cfg, group):
    """Build the temp branch, run the checks on it, delete it. Returns (state, reasons, base sha that was tested)."""
    base_sha = head_sha(api, cfg["base"])
    name = cfg["test_prefix"] + "-".join(str(p["number"]) for p in group)
    api.request("POST", f"/repos/{api.repo}/git/refs", {"ref": f"refs/heads/{name}", "sha": base_sha})
    try:
        tip = base_sha
        for pr in group:
            try:
                made = api.request("POST", f"/repos/{api.repo}/merges", {
                    "base": name, "head": pr["head"]["sha"], "commit_message": f"Test merge of #{pr['number']}"})
            except bot.ApiError as e:
                if e.status != 409:
                    raise
                return plan.RED, [f"#{pr['number']} conflicts with {bot.code(cfg['base'])} (merged on top of the queue)"], base_sha
            tip = made.get("sha") or tip
        if tip == base_sha:
            return plan.RED, ["the PRs add nothing to " + bot.code(cfg["base"])], base_sha
        dispatch(api, cfg, name)
        deadline = cfg["clock"]() + cfg["timeout_minutes"] * 60
        while True:
            st = commit_state(api, tip, name, cfg["tested_checks"])
            if st["state"] != plan.WAIT:
                failed = [f"required check {bot.code(n)} failed on the merged result" for n in st["failed"]]
                return st["state"], failed or st["reasons"], base_sha
            if cfg["clock"]() > deadline:
                return plan.RED, [f"the checks did not finish within {cfg['timeout_minutes']} minutes"], base_sha
            cfg["sleep"](cfg["poll_seconds"])
    finally:
        api.request("DELETE", f"/repos/{api.repo}/git/refs/heads/{name}")


def land(api, cfg, group, tested_base):
    """Merge every PR of a green group with its exact head sha. Returns the PR numbers merged. Stops at the first PR
    that fails the re-check (the rest were tested together with it and are queued again)."""
    if head_sha(api, cfg["base"]) != tested_base:
        return MOVED
    pr_cfg = {"target_branches": [cfg["base"]], "required_checks": cfg["pr_checks"],
              "protected_paths": cfg["protected_paths"], "accept_dispatch_runs": True, "sleep": cfg["sleep"]}
    merged = []
    for pr in group:
        fresh = api.get(f"/repos/{api.repo}/pulls/{pr['number']}")
        decision, _ = bot.evaluate(api, fresh, pr_cfg)
        if decision != "merge" or fresh["head"]["sha"] != pr["head"]["sha"] or fresh.get("_sync_exempt"):
            break
        api.request("PUT", f"/repos/{api.repo}/pulls/{pr['number']}/merge",
                    {"merge_method": "merge", "sha": pr["head"]["sha"]})
        merged.append(pr["number"])
    return merged


def process(api, cfg, group, rows):
    """Test a group; on red split it. Appends one result row per PR it decided. Returns True if the base moved."""
    state, reasons, tested_base = test_group(api, cfg, group)
    if state == plan.GREEN:
        landed = land(api, cfg, group, tested_base)
        if landed == MOVED:
            return True
        rows += [{"pr": n, "decision": "merged", "reasons": []} for n in landed]
        if landed:   # a merge made with the Actions token starts no push run: the bot dispatches the watched checks
            try:
                dispatch(api, cfg, cfg["base"])
            except bot.ApiError as e:
                print(f"warning: merged, but dispatching the checks on {cfg['base']} failed: {bot.code(e)}", file=sys.stderr)
        return False
    halves = plan.split(group)
    if not halves:
        pr = group[0]
        bot.refuse(api, pr, [f"the merged result with {bot.code(cfg['base'])} failed its checks:"] + reasons)
        rows.append({"pr": pr["number"], "decision": "refuse", "reasons": reasons})
        return False
    return any(process(api, cfg, half, rows) for half in halves)


def run(api, cfg, dry_run):
    """One pass over the queue. Returns result rows (one per PR decided)."""
    ready, rows = queue(api, cfg, dry_run)
    if dry_run:
        return rows + [{"pr": p["number"], "decision": "merge", "reasons": [], "dry_run": True} for p in ready]
    for ref in api.paged(f"/repos/{api.repo}/git/matching-refs/heads/{cfg['test_prefix']}"):   # left by a crashed run
        api.request("DELETE", f"/repos/{api.repo}/git/{ref['ref']}")
    while ready:
        before = len(rows)
        if process(api, cfg, plan.take_group(ready, cfg["group_size"]), rows) or len(rows) == before:
            break   # the base moved, or nothing was decided: the next run starts over
        ready, _ = queue(api, cfg, dry_run)
    return rows


def main(api, cfg, dry_run):
    try:
        rows = run(api, cfg, dry_run)
    except Exception as e:  # report, exit 1
        print(f"error: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    for r in rows:
        print(json.dumps(r))
    return 0
