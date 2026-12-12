"""Post-merge watch: if the integration branch is red after a merge, re-run once, then revert the last merge (the whole group it landed with).

Reads the required jobs on the head of the base branch (runs the bot dispatched after its merge). Decision logic is in
`plan.watch_decision`. The revert is a normal commit (the tree of the merge commit's first parent) added with a
non-forced ref update, so it fails safe if the branch moved. A merged PR cannot be reopened on GitHub, so the PR gets
a comment with the failure and the label `next:reverted` (configurable) for its owner to pick up. A group landed together (`Next-group:` trailer on its merge commits) is reverted
as a whole by one commit, and the checks are dispatched on the revert commit.
"""
import base64
import json
import sys

import botvaerk_merge_bot as bot

from . import plan
from .common import commit_state, dispatch, head_sha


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


def group_merges(api, head_commit, numbers):
    """The merge commits of the group (oldest first) when the head is the last of them, else None: walks the first
    parents and requires exactly the group's PR numbers."""
    chain, commit = [head_commit], head_commit
    while len(chain) < len(numbers):
        commit = api.get(f"/repos/{api.repo}/commits/{commit['parents'][0]['sha']}")
        chain.append(commit)
    found = [plan.revert_target(c)[0] for c in reversed(chain)]
    return list(reversed(chain)) if found == numbers else None


MAX_SYNCS = 20   # sync merges the watch looks through


def blobs(api, tree_sha):
    """{path: (mode, sha)} of every file of a tree, or None if GitHub truncated the listing."""
    tree = api.get(f"/repos/{api.repo}/git/trees/{tree_sha}?recursive=1")
    if tree.get("truncated"):
        return None
    return {e["path"]: (e["mode"], e["sha"]) for e in tree["tree"] if e["type"] != "tree"}


def sync_free_tree(api, head_commit, merged, before):
    """Tree for a revert on top of sync merges: the head tree with every file the PR merge(s) changed put back to its
    version before them. (body of the create-tree call, reason): no body when a sync merge changed one of those files again."""
    trees = [blobs(api, c["commit"]["tree"]["sha"]) for c in (before, merged, head_commit)]
    if None in trees:
        return None, "the file list of the tree is too large to compare"
    restore, touched = plan.untouched_since(*trees)
    if touched:
        return None, f"the sync merges on top changed files of the merge again ({', '.join(touched[:5])})"
    entries = [{"path": p, "mode": trees[0][p][0], "type": "blob", "sha": trees[0][p][1]} if p in trees[0]
               else {"path": p, "mode": trees[1][p][0], "type": "blob", "sha": None} for p in restore]
    return {"base_tree": head_commit["commit"]["tree"]["sha"], "tree": entries}, ""


def revert_plan(api, cfg, head):
    """What reverting the head of base would be: (PR numbers, tree of the revert commit, reason). No PR numbers and a
    reason when it is not safe. The head may be a chain of `Merge <main> into <base>` sync commits on top of the PR merge
    (or of the last merge of a group): then the tree is the head tree with the files of the merge(s) restored, only if no sync
    commit touched them. The tree is a sha, or the body of the create-tree call (nothing is written here)."""
    default = api.get(f"/repos/{api.repo}")["default_branch"]
    top = commit = api.get(f"/repos/{api.repo}/commits/{head}")
    synced = 0
    while plan.is_sync_merge(commit, default, cfg["base"]):
        main = api.get(f"/repos/{api.repo}/compare/{default}...{commit['parents'][1]['sha']}").get("status")
        if main not in ("identical", "behind") or synced >= MAX_SYNCS:   # not a commit of main: not a sync
            return [], None, "the sync merges on top of the last pull request merge cannot be looked through"
        commit, synced = api.get(f"/repos/{api.repo}/commits/{commit['parents'][0]['sha']}"), synced + 1
    number, why = plan.revert_target(commit)
    if number is None:
        return [], None, why
    numbers = plan.group_numbers(commit) or [number]
    chain = group_merges(api, commit, numbers) if len(numbers) > 1 else [commit]
    if chain is None or numbers[-1] != number:
        return [], None, "the head of next is not the last merge of its tested group"
    parent = api.get(f"/repos/{api.repo}/commits/{chain[0]['parents'][0]['sha']}")
    if not synced:
        return numbers, parent["commit"]["tree"]["sha"], ""
    tree, why = sync_free_tree(api, top, commit, parent)
    return (numbers, tree, "") if tree else ([], None, why)


def revert(api, cfg, head, failed):
    """Revert the merge commit at the head of base, or the whole group it landed with (the tree before the first merge of
    the group), so no culprit stays, also when sync merges of main sit on top. Returns (PR numbers, reason): [] and a
    reason when it is not safe."""
    numbers, tree, why = revert_plan(api, cfg, head)
    if not numbers:
        return [], why
    if isinstance(tree, dict):
        tree = api.request("POST", f"/repos/{api.repo}/git/trees", tree)["sha"]
    names = ", ".join(bot.code(n) for n in failed) or "the required checks"
    prs = ", ".join(f"#{n}" for n in numbers)
    new = api.request("POST", f"/repos/{api.repo}/git/commits", {
        "message": f"Revert {prs}\n\nThis reverts {head}: {cfg['base']} was red after the merge "
                   f"({', '.join(failed) or 'required checks'}).",
        "tree": tree, "parents": [head]})
    api.request("PATCH", f"/repos/{api.repo}/git/refs/heads/{cfg['base']}", {"sha": new["sha"], "force": False})
    try:
        dispatch(api, cfg, cfg["base"])   # the revert commit is checked like every other head
    except bot.ApiError as e:
        print(f"warning: reverted, but dispatching the checks on {cfg['base']} failed: {bot.code(e)}", file=sys.stderr)
    body = (f"The merge bot reverted {prs} on {bot.code(cfg['base'])} because {names} failed on it, also after a "
            f"re-run. The revert is the normal commit `{new['sha'][:7]}`; nothing was force-pushed.\n\n"
            "A merged PR cannot be reopened. Owner: fix the cause, merge the base branch into your branch (revert "
            f"the revert if you reuse the same branch), run the checks and ask for a merge again with `{bot.LABEL}`."
            + bot.FOOTER)
    for n in numbers:
        api.request("POST", f"/repos/{api.repo}/issues/{n}/comments", {"body": body})
        api.request("POST", f"/repos/{api.repo}/issues/{n}/labels", {"labels": [cfg["revert_label"]]})
    return numbers, ""


def freeze(api, cfg, strict=False):
    """None when the base branch may take a landing or a sync. Else {"reason", "unblock"}: base is not verified green, so
    nothing lands on it (a revert target must not be buried and a second PR must not land on a red base).

    green                          free        known flake red       free (the watch never reverts it)
    running checks                 frozen      ... of a revert commit free (the revert is the repair)
    red, the watch will act        frozen      (re-run, or a revert it can make)
    red, not revertible            frozen, but a PR with the unblock label (the PR that repairs base) may land
    `strict` also freezes a head the bot has dispatched nothing on yet (e.g. right after its own landing)."""
    head = head_sha(api, cfg["base"])
    st = commit_state(api, head, cfg["base"], cfg["tested_checks"])
    if st["state"] == plan.GREEN:
        return None
    if st["state"] == plan.WAIT:
        if not (st["seen"] or strict) or plan.is_revert_commit(api.get(f"/repos/{api.repo}/commits/{head}")):
            return None
        return {"reason": f"{cfg['base']} is still being checked, waiting for the checks", "unblock": False}
    action = plan.watch_decision(st["state"], st["attempt"], st["failed"], known_flakes(api, cfg))
    if action == "flake":
        return None
    if action == "rerun" or revert_plan(api, cfg, head)[0]:
        return {"reason": f"{cfg['base']} is red, waiting for the watch", "unblock": False}
    return {"reason": f"{cfg['base']} is red and the watch cannot revert it; only a PR with the label "
                      f"{cfg['unblock_label']} (the repair) lands", "unblock": True}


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
    numbers, why = revert(api, cfg, head, st["failed"])
    if not numbers:
        row.update(decision="report", reasons=[why + ", so the bot does not revert; fix it by hand"] + row["reasons"])
    else:
        row["pr"] = numbers[-1]
        row["prs"] = numbers
    return row


def main(api, cfg, dry_run):
    try:
        row = run(api, cfg, dry_run)
    except Exception as e:
        print(f"error: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    print(json.dumps(row))
    return 1 if row["decision"] == "report" else 0
