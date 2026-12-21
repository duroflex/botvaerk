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

from . import plan, report
from .common import age_minutes, commit_state, dispatch, head_sha, pusher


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
        return None, f"the sync merges on top changed files of the merge again ({bot.code(', '.join(touched[:5]))})"
    if unsafe := plan.unsafe_restore(*trees):   # GitHub may refuse such a tree: report instead of a write that can fail
        return None, bot.code(unsafe, 300) + " and a tree that puts it back may be refused by GitHub"
    entries = [{"path": p, "mode": (v := trees[0].get(p) or trees[1][p])[0], "type": plan.entry_type(v[0]),
                "sha": trees[0][p][1] if p in trees[0] else None} for p in restore]
    return {"base_tree": head_commit["commit"]["tree"]["sha"], "tree": entries}, ""


def revert_plan(api, cfg, head):
    """What reverting the head of base would be: (PR numbers, tree of the revert commit, reason, merge commits). No PR
    numbers and a reason when it is not safe. The head may be a chain of `Merge <main> into <base>` sync commits on top of
    the PR merge (or of the last merge of a group): then the tree is the head tree with the files of the merge(s)
    restored, only if no sync commit touched them. The tree is a sha, or the body of the create-tree call (nothing is
    written here). The merge commits are the PR merges that are reverted (oldest first), never the sync merges."""
    default = api.get(f"/repos/{api.repo}")["default_branch"]
    top = commit = api.get(f"/repos/{api.repo}/commits/{head}")
    synced = 0
    while plan.is_sync_merge(commit, default, cfg["base"]):
        main = api.get(f"/repos/{api.repo}/compare/{default}...{commit['parents'][1]['sha']}").get("status")
        if main not in ("identical", "behind") or synced >= MAX_SYNCS:   # not a commit of main: not a sync
            return [], None, "the sync merges on top of the last pull request merge cannot be looked through", []
        commit = api.get(f"/repos/{api.repo}/commits/{commit['parents'][0]['sha']}")
        synced += 1
    number, why = plan.revert_target(commit)
    if number is None:
        return [], None, why, []
    numbers = plan.group_numbers(commit) or [number]
    chain = group_merges(api, commit, numbers) if len(numbers) > 1 else [commit]
    if chain is None or numbers[-1] != number:
        return [], None, "the head of next is not the last merge of its tested group", []
    parent = api.get(f"/repos/{api.repo}/commits/{chain[0]['parents'][0]['sha']}")
    if not synced:
        return numbers, parent["commit"]["tree"]["sha"], "", chain
    tree, why = sync_free_tree(api, top, commit, parent)
    return (numbers, tree, "", chain) if tree else ([], None, why, [])


def revert_message(cfg, head, failed, numbers, chain):
    """Names the PR merges that are reverted (not the sync merges that may sit on top of them)."""
    merges = ", ".join(f"{c.get('sha') or '?'}"[:7] + f" (#{n})" for c, n in zip(chain, numbers))
    on_top = f" The head {head[:7]} had sync merges of the default branch on top of it; they stay." if chain and \
        (chain[-1].get("sha") or head) != head else ""
    return (f"Revert {', '.join(f'#{n}' for n in numbers)}\n\nThis reverts the merge of pull request "
            f"{merges}: {cfg['base']} was red after it ({', '.join(failed) or 'required checks'}).{on_top}")


def revert(api, cfg, head, failed):
    """Revert the merge commit at the head of base, or the whole group it landed with (the tree before the first merge of
    the group), so no culprit stays, also when sync merges of main sit on top. Returns (PR numbers, reason, kind): no
    numbers, a reason and the kind when nothing was reverted: "plan" (not safe, nothing written), "moved" (base moved
    meanwhile, nothing to do) or "write" (the writes failed: the freeze no longer applies, see `freeze`)."""
    numbers, tree, why, chain = revert_plan(api, cfg, head)
    if not numbers:
        return [], why, "plan"
    prs = ", ".join(f"#{n}" for n in numbers)
    try:
        if isinstance(tree, dict):
            tree = api.request("POST", f"/repos/{api.repo}/git/trees", tree)["sha"]
        push = pusher(api, cfg)   # the App token (if any) also authors the revert commit: see made_by_bot
        new = push.request("POST", f"/repos/{api.repo}/git/commits", {
            "message": revert_message(cfg, head, failed, numbers, chain), "tree": tree, "parents": [head]})
        push.request("PATCH", f"/repos/{api.repo}/git/refs/heads/{cfg['base']}", {"sha": new["sha"], "force": False})
    except bot.ApiError as e:
        if e.status == 422 and head_sha(api, cfg["base"]) != head:
            return [], f"{cfg['base']} moved while the revert was prepared; nothing was changed", "moved"
        return [], f"writing the revert of {prs} failed ({bot.code(e, 200)})", "write"
    names = ", ".join(bot.code(n) for n in failed) or "the required checks"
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
    return numbers, "", ""


def alert(api, cfg, head, lines, write_failed=False):
    """The issue of this head (see report.py): its number, or None in a dry run or when GitHub refuses the write."""
    if getattr(api, "dry_run", False):
        return None
    try:
        return report.report(api, cfg, head, lines, write_failed)
    except bot.ApiError as e:
        print(f"warning: could not open or update the issue about {cfg['base']}: {bot.code(e)}", file=sys.stderr)
        return None


def freeze(api, cfg, strict=False):
    """None when the base branch may take a landing or a sync. Else {"reason", "unblock"}: base is not verified green, so
    nothing lands on it (a revert target must not be buried and a second PR must not land on a red base).

    green                          free        known flake red       free (the watch never reverts it)
    running checks                 frozen      ... of a revert commit free (the revert is the repair)
    red, the watch will act        frozen      (re-run, or a revert it can make)
    red, not revertible            frozen, but a PR with the unblock label (the PR that repairs base) may land
    red, the revert write failed   same as not revertible (the watch reported it in an issue)
    red, no failed run             same as not revertible: a required job is missing from the bot runs (skipped, renamed,
                                   typo in tested_checks); the watch reports it and neither re-runs nor reverts
    `strict` also freezes a head the bot has dispatched nothing on yet (e.g. right after its own landing).
    No bot verdict: the timer starts at the oldest bot run of a check workflow; while there is none (the watch has not
    started the checks) the freeze never times out. A head checked or frozen for more than `timeout_minutes` is reported in the issue `next is red: <sha>`; checks still
    queued or running after `freeze_timeout_minutes` no longer freeze (and are reported), so a lost run cannot hold base."""
    head = head_sha(api, cfg["base"])
    st = commit_state(api, head, cfg["base"], cfg["tested_checks"], cfg["check_workflows"])
    if st["state"] == plan.GREEN:
        return None
    if st["state"] == plan.WAIT:
        if not (st["seen"] or strict) or plan.is_revert_commit(api.get(f"/repos/{api.repo}/commits/{head}")):
            return None
        not_started = bool(st["unchecked"]) and st["checks_since"] is None   # the watch has not dispatched the checks yet
        age = age_minutes(cfg, st["checks_since"] if st["unchecked"] else st["pending_since"])
        if age is not None and age > cfg["freeze_timeout_minutes"]:
            alert(api, cfg, head, [f"checks on {bot.code(cfg['base'])} have been queued or running for more than "
                                   f"{cfg['freeze_timeout_minutes']} minutes: the freeze no longer applies; look at the runs"])
            return None
        if not_started:   # never lifts the freeze, but a person should hear of it (generic alert: "the watch has not started...")
            age = age_minutes(cfg, st["since"])
        frozen = {"reason": f"{cfg['base']} is still being checked, waiting for the checks", "unblock": False}
        if st["unchecked"]:
            frozen["reason"] = f"{cfg['base']} has no bot verdict yet, waiting for the watch to start the checks"
    elif st["missing"]:
        age = age_minutes(cfg, st["since"])
        frozen = {"reason": f"{cfg['base']} is red because a required job is missing from the bot runs (see the issue "
                            f"{report.title(head)}); only a PR with the label {cfg['unblock_label']} (the repair) lands",
                  "unblock": True}
    else:
        action = plan.watch_decision(st["state"], st["attempt"], st["failed"], known_flakes(api, cfg))
        if action == "flake":
            return None
        age = age_minutes(cfg, st["since"])
        if action == "revert" and report.revert_failed(api, head):
            frozen = {"reason": f"{cfg['base']} is red and the watch failed to revert it (see the issue "
                                f"{report.title(head)}); only a PR with the label {cfg['unblock_label']} (the repair) lands",
                      "unblock": True}
        elif action == "rerun" or revert_plan(api, cfg, head)[0]:
            frozen = {"reason": f"{cfg['base']} is red, waiting for the watch", "unblock": False}
        else:
            frozen = {"reason": f"{cfg['base']} is red and the watch cannot revert it; only a PR with the label "
                                f"{cfg['unblock_label']} (the repair) lands", "unblock": True}
    if age is not None and age > cfg["timeout_minutes"] and not frozen["unblock"]:
        alert(api, cfg, head, [f"{bot.code(cfg['base'])} has been frozen for more than {cfg['timeout_minutes']} minutes: "
                               f"{frozen['reason']}"])   # no running minutes in the text: the issue gets one comment, not one per run
    return frozen


FRESH_MINUTES = 10   # a head the bot just landed gets its checks from the queue within about a minute


BOT_LOGIN = "github-actions[bot]"


def made_by_bot(commit, bot_login=None):
    """The bot's own heads (queue landings, sync merges, reverts) are made with GITHUB_TOKEN: author `github-actions[bot]`
    (or a `Next-group:` trailer). With a push App (`push_environment`) the revert commit's author is the App's bot, so
    `bot_login` (e.g. `my-merge-app[bot]`) is accepted too; github-actions[bot] always is. Their commit date is when they were built (a landing: on next-test, before the checks
    ran), not when they reached base, and the queue, sync and revert paths dispatch their own checks."""
    author = (commit.get("author") or {}).get("login") or ((commit.get("commit") or {}).get("author") or {}).get("name") or ""
    message = (commit.get("commit") or {}).get("message") or ""
    logins = {BOT_LOGIN, (bot_login or "").strip().lower()} - {""}
    return author.lower() in logins or any(line.startswith("Next-group:") for line in message.splitlines())


def settled(api, cfg, head):
    """A head with no bot run at all that a person made (hand merge) and that is older than FRESH_MINUTES. Never a head the
    bot made itself: its own paths start the checks."""
    commit = api.get(f"/repos/{api.repo}/commits/{head}")
    if made_by_bot(commit, cfg.get("bot_login")):
        return False
    age = age_minutes(cfg, ((commit.get("commit") or {}).get("committer") or {}).get("date"))
    return age is not None and age > FRESH_MINUTES


def run(api, cfg, dry_run):
    head = head_sha(api, cfg["base"])
    st = commit_state(api, head, cfg["base"], cfg["tested_checks"], cfg["check_workflows"])
    flakes = known_flakes(api, cfg) if st["state"] == plan.RED else set()
    action = "report" if st["missing"] else plan.watch_decision(st["state"], st["attempt"], st["failed"], flakes)
    if st["rerun_now"]:   # a finished run failed for the first time: re-run it now, do not wait for the other runs (nor revert before it ran again)
        action = "rerun"
    if action == "wait" and st["unchecked"] and (st["seen"] or settled(api, cfg, head)):
        action = "dispatch"   # no bot verdict on this head (a person merged or dispatched): the watch starts the checks itself
    if action == "wait" and not st["seen"] and not cfg["check_workflows"]:
        print(f"warning: {head[:7]} on {cfg['base']} has no bot run and the watch job has no check_workflows, so it can never "
              f"start the checks, sync or report on this head; give the watch job check_workflows", file=sys.stderr)
    row = {"branch": cfg["base"], "head": head, "decision": action, "reasons": st["reasons"] if action != "ok" else []}
    if action == "dispatch" and not dry_run:   # only the missing workflows: the others have a bot run (queued, running or done)
        dispatch(api, {**cfg, "check_workflows": st["unchecked"]}, cfg["base"])
        return row
    if dry_run or action in ("ok", "wait", "flake"):
        return row
    if st["missing"]:   # nothing failed, so nothing to re-run or revert: a person fixes the config (or the job) and closes the issue
        row["issue"] = alert(api, cfg, head, row["reasons"])
        return row
    if action == "rerun":   # rerun_now (early, others still going), else every failed run (all finished, e.g. a non-required job or no job failed)
        for run_id in st["rerun_now"] or st["failed_runs"]:
            api.request("POST", f"/repos/{api.repo}/actions/runs/{run_id}/rerun-failed-jobs")
        return row
    numbers, why, kind = revert(api, cfg, head, st["failed"])
    if kind == "moved":
        row.update(decision="wait", reasons=[why])
    elif not numbers:
        what = "so the bot does not revert; fix it by hand" if kind == "plan" else \
            f"so the freeze no longer applies to a PR with the label {cfg['unblock_label']}; fix it by hand"
        row.update(decision="report", reasons=[why + ", " + what] + row["reasons"])
        row["issue"] = alert(api, cfg, head, row["reasons"], write_failed=kind == "write")
    else:
        row["pr"] = numbers[-1]
        row["prs"] = numbers
    return row


WROTE = ("dispatch", "rerun", "revert", "report")   # watch decisions that wrote something (or need a person): no sync in that run


def sync_row(api, cfg, dry_run, row=None):
    """After the watch's own work: bring main into base when base is not frozen (same rule as the queue: never move a
    red or unverified head). None while frozen. This makes main reach base without PR activity: the push-triggered
    sync run shares a concurrency group with the queue and can be replaced while a long queue run is pending.

    The watch group runs in parallel with the write group (queue, sync); that is safe: the sync is the merges API (a
    normal merge commit that GitHub refuses on a conflict) and the queue never forces its ref update
    (`tested_merge.land`: PATCH with force false, 422 and a moved base = MOVED, nothing lands, the next run starts
    over). A conflict behaves as in the sync action: nothing changed, issue opened or commented, row `conflict`."""
    from . import sync_main   # sync_main imports freeze from this module
    if cfg["trunk"]:   # trunk mode: base is the default branch, nothing to sync
        return None
    if row and (row["decision"] in WROTE or row.get("pr")):   # the next watch run syncs, on a head with a clean verdict
        return None
    if freeze(api, cfg, strict=True):   # strict: a head with no bot run yet (a fresh landing) is not verified green
        return None
    return sync_main.run(api, cfg, dry_run, check_freeze=False)


def main(api, cfg, dry_run):
    try:
        row = run(api, cfg, dry_run)
    except Exception as e:
        print(f"error: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    print(json.dumps(row))
    code = 1 if row["decision"] == "report" and not row.get("issue") else 0   # an open issue is the signal
    try:
        synced = sync_row(api, cfg, dry_run, row)
    except Exception as e:
        print(f"error: syncing {cfg['base']}: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    if synced:
        print(json.dumps(synced))
        # A conflict whose issue is written is the signal (exit 0, so the scheduled run and the release-pr job are not
        # blocked every 10 minutes); the watch fails only when the issue is missing or the compare status is unknown.
        if synced["decision"] == "report" or (synced["decision"] == "conflict" and not synced.get("issue")):
            code = 1
    return code
