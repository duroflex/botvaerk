"""Post-merge watch: if the base branch is red after a merge, re-run once, then revert the last merge (the whole group it landed with).

Reads the required jobs on the head of the base branch (runs the bot dispatched after its merge). Decision logic is in
`plan.watch_decision`. The revert is a normal commit (the tree of the merge commit's first parent) added with a
non-forced ref update, so it fails safe if the branch moved. A merged PR cannot be reopened on GitHub, so the PR gets
a comment with the failure and the label `next:reverted` (configurable) for its owner to pick up. A group landed together (`Next-group:` trailer on its merge commits) is reverted
as a whole by one commit, and the checks are dispatched on the revert commit.
"""
import json
import sys

import botvaerk_merge_bot as bot
from botvaerk_forge import ForgeError

from . import plan, releases, report, wake
from .common import (PROVEN, UNPROVEN, age_minutes, commit_state, dispatch, log_proof, pusher, tested_proof,
                     unbuilt)


def known_flakes(forge, cfg):
    """The flake list is read from the default branch, never from the (possibly red) base branch or a PR."""
    if not cfg["flake_file"]:
        return set()
    text = forge.file_text(cfg["flake_file"], forge.default_branch())
    return set() if text is None else plan.parse_flakes(text)


def group_merges(forge, head_commit, numbers):
    """The merge commits of the group (oldest first) when the head is the last of them, else None: walks the first
    parents and requires exactly the group's PR numbers."""
    chain, commit = [head_commit], head_commit
    while len(chain) < len(numbers):
        commit = forge.get_commit(commit['parents'][0]['sha'])
        chain.append(commit)
    found = [plan.revert_target(c)[0] for c in reversed(chain)]
    return list(reversed(chain)) if found == numbers else None


def revert_plan(forge, cfg, head):
    """What reverting the head of base would be: (PR numbers, tree of the revert commit, reason, merge commits). No PR
    numbers and a reason when it is not safe. Nothing is written here. The merge commits are the PR merges that are
    reverted (oldest first)."""
    commit = forge.get_commit(head)
    number, why = plan.revert_target(commit)
    if number is None:
        return [], None, why, []
    numbers = plan.group_numbers(commit) or [number]
    chain = group_merges(forge, commit, numbers) if len(numbers) > 1 else [commit]
    if chain is None or numbers[-1] != number:
        return [], None, "the head of the base branch is not the last merge of its tested group", []
    parent = forge.get_commit(chain[0]['parents'][0]['sha'])
    return numbers, parent["commit"]["tree"]["sha"], "", chain


def revert_message(cfg, failed, numbers, chain):
    """Names the PR merges that are reverted."""
    merges = ", ".join(f"{c.get('sha') or '?'}"[:7] + f" (#{n})" for c, n in zip(chain, numbers))
    return (f"Revert {', '.join(f'#{n}' for n in numbers)}\n\nThis reverts the merge of pull request "
            f"{merges}: {cfg['base']} was red after it ({', '.join(failed) or 'required checks'}).")


def revert(forge, cfg, head, failed):
    """Revert the merge commit at the head of base, or the whole group it landed with (the tree before the first merge of
    the group), so no culprit stays. Returns (PR numbers, reason, kind): no
    numbers, a reason and the kind when nothing was reverted: "plan" (not safe, nothing written), "moved" (base moved
    meanwhile, nothing to do) or "write" (the writes failed: the freeze no longer applies, see `freeze`)."""
    numbers, tree, why, chain = revert_plan(forge, cfg, head)
    if not numbers:
        return [], why, "plan"
    prs = ", ".join(f"#{n}" for n in numbers)
    releases.check(forge, cfg)   # a revert moves base like a landing does
    try:
        push = pusher(forge, cfg)   # the App token (if any) also authors the revert commit: see made_by_bot
        new = push.create_commit(revert_message(cfg, failed, numbers, chain), tree, [head])
        push.move_branch(cfg["base"], new["sha"])
    except ForgeError as e:
        if e.status == 422 and forge.branch_sha(cfg["base"]) != head:
            return [], f"{cfg['base']} moved while the revert was prepared; nothing was changed", "moved"
        return [], f"writing the revert of {prs} failed ({bot.code(e, 200)})", "write"
    names = ", ".join(bot.code(n) for n in failed) or "the required checks"
    try:
        dispatch(forge, cfg, cfg["base"])   # the revert commit is checked like every other head
    except ForgeError as e:
        print(f"warning: reverted, but dispatching the checks on {cfg['base']} failed: {bot.code(e)}", file=sys.stderr)
    body = (f"The merge bot reverted {prs} on {bot.code(cfg['base'])} because {names} failed on it, also after a "
            f"re-run. The revert is the normal commit `{new['sha'][:7]}`; nothing was force-pushed.\n\n"
            "A merged PR cannot be reopened. Owner: fix the cause, merge the base branch into your branch (revert "
            f"the revert if you reuse the same branch), run the checks and ask for a merge again with `{bot.LABEL}`."
            + bot.FOOTER)
    for n in numbers:
        forge.add_comment(n, body)
        forge.add_labels(n, [cfg["revert_label"]])
    return numbers, "", ""


def alert(forge, cfg, head, lines, write_failed=False):
    """The issue of this head (see report.py): its number, or None in a dry run or when GitHub refuses the write."""
    if forge.dry_run:
        return None
    try:
        return report.report(forge, cfg, head, lines, write_failed)
    except ForgeError as e:
        print(f"warning: could not open or update the issue about {cfg['base']}: {bot.code(e)}", file=sys.stderr)
        return None


def freeze(forge, cfg, strict=False):
    """None when the base branch may take a landing. Else {"reason", "unblock"}: base is not verified green, so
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
    head = forge.branch_sha(cfg["base"])
    st = commit_state(forge, head, cfg["base"], cfg["tested_checks"], cfg["check_workflows"])
    if st["state"] == plan.GREEN:
        return None
    if st["state"] == plan.WAIT and unbuilt(st, cfg):
        proven_head, verdict, _ = tested_proof(forge, cfg)
        if verdict == PROVEN and proven_head == head:
            return None
    if st["state"] == plan.WAIT:
        if not (st["seen"] or strict) or plan.is_revert_commit(forge.get_commit(head)):
            return None
        not_started = bool(st["unchecked"]) and st["checks_since"] is None   # the watch has not dispatched the checks yet
        age = age_minutes(cfg, st["checks_since"] if st["unchecked"] else st["pending_since"])
        if age is not None and age > cfg["freeze_timeout_minutes"]:
            alert(forge, cfg, head, [f"checks on {bot.code(cfg['base'])} have been queued or running for more than "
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
        action = plan.watch_decision(st["state"], st["attempt"], st["failed"], known_flakes(forge, cfg))
        if action == "flake":
            return None
        age = age_minutes(cfg, st["since"])
        if action == "revert" and report.revert_failed(forge, head):
            frozen = {"reason": f"{cfg['base']} is red and the watch failed to revert it (see the issue "
                                f"{report.title(head)}); only a PR with the label {cfg['unblock_label']} (the repair) lands",
                      "unblock": True}
        elif action == "rerun" or revert_plan(forge, cfg, head)[0]:
            frozen = {"reason": f"{cfg['base']} is red, waiting for the watch", "unblock": False}
        else:
            frozen = {"reason": f"{cfg['base']} is red and the watch cannot revert it; only a PR with the label "
                                f"{cfg['unblock_label']} (the repair) lands", "unblock": True}
    if age is not None and age > cfg["timeout_minutes"] and not frozen["unblock"]:
        alert(forge, cfg, head, [f"{bot.code(cfg['base'])} has been frozen for more than {cfg['timeout_minutes']} minutes: "
                               f"{frozen['reason']}"])   # no running minutes in the text: the issue gets one comment, not one per run
    return frozen


FRESH_MINUTES = 10   # a head the bot just landed gets its checks from the queue within about a minute


BOT_LOGIN = "github-actions[bot]"


def made_by_bot(commit, bot_login=None):
    """The bot's own heads (queue landings, reverts) are made with GITHUB_TOKEN: author `github-actions[bot]`
    (or a `Next-group:` trailer). With a push App (`push_environment`) the revert commit's author is the App's bot, so
    `bot_login` (e.g. `my-merge-app[bot]`) is accepted too; github-actions[bot] always is. Their commit date is when they were built (a landing: on the test branch, before the checks
    ran), not when they reached base, and the queue and revert paths dispatch their own checks."""
    author = (commit.get("author") or {}).get("login") or ((commit.get("commit") or {}).get("author") or {}).get("name") or ""
    message = (commit.get("commit") or {}).get("message") or ""
    logins = {BOT_LOGIN, (bot_login or "").strip().lower()} - {""}
    return author.lower() in logins or any(line.startswith("Next-group:") for line in message.splitlines())


def settled(forge, cfg, head):
    """A head with no bot run at all that a person made (hand merge) and that is older than FRESH_MINUTES. Never a head the
    bot made itself: its own paths start the checks."""
    commit = forge.get_commit(head)
    if made_by_bot(commit, cfg.get("bot_login")):
        return False
    age = age_minutes(cfg, ((commit.get("commit") or {}).get("committer") or {}).get("date"))
    return age is not None and age > FRESH_MINUTES


def run(forge, cfg, dry_run):
    if not dry_run:
        wake.wake_after_release(forge, cfg)
    head = forge.branch_sha(cfg["base"])
    st = commit_state(forge, head, cfg["base"], cfg["tested_checks"], cfg["check_workflows"])
    flakes = known_flakes(forge, cfg) if st["state"] == plan.RED else set()
    action = "report" if st["missing"] else plan.watch_decision(st["state"], st["attempt"], st["failed"], flakes)
    if st["rerun_now"]:   # a finished run failed for the first time: re-run it now, do not wait for the other runs (nor revert before it ran again)
        action = "rerun"
    if action == "wait" and unbuilt(st, cfg):   # no check run on base: did the group test already prove this head?
        proven_head, verdict, why = tested_proof(forge, cfg)
        log_proof(cfg, proven_head, verdict, why)
        if proven_head == head and verdict == PROVEN:
            action = "ok"
        elif proven_head == head and verdict == UNPROVEN:
            action = "dispatch"   # the queue may have skipped these checks: run them now
    if action == "wait" and st["unchecked"] and (st["seen"] or settled(forge, cfg, head)):
        action = "dispatch"   # no bot verdict on this head (a person merged or dispatched): the watch starts the checks itself
    if action == "wait" and not st["seen"] and not cfg["check_workflows"]:
        print(f"warning: {head[:7]} on {cfg['base']} has no bot run and the watch job has no check_workflows, so it can never "
              f"start the checks or report on this head; give the watch job check_workflows", file=sys.stderr)
    row = {"branch": cfg["base"], "head": head, "decision": action, "reasons": st["reasons"] if action != "ok" else []}
    if action == "dispatch" and not dry_run:   # only the missing workflows: the others have a bot run (queued, running or done)
        dispatch(forge, {**cfg, "check_workflows": st["unchecked"]}, cfg["base"])
        return row
    if not dry_run and action in ("ok", "flake"):   # base is free again: wake a queue that waited for it (#418)
        wake.wake(forge, cfg)
    elif not dry_run and action == "wait":   # checks still open, freeze may be over (#420); never with a re-run pending (#425)
        wake.wake(forge, cfg, free=lambda: freeze(forge, cfg, strict=True) is None)   # strict: never onto an unchecked head
    if dry_run or action in ("ok", "wait", "flake"):
        return row
    if st["missing"]:   # nothing failed, so nothing to re-run or revert: a person fixes the config (or the job) and closes the issue
        row["issue"] = alert(forge, cfg, head, row["reasons"])
        return row
    if action == "rerun":   # rerun_now (early, others still going), else every failed run (all finished, e.g. a non-required job or no job failed)
        for run_id in st["rerun_now"] or st["failed_runs"]:
            forge.rerun_failed_jobs(run_id)
        return row
    try:
        numbers, why, kind = revert(forge, cfg, head, st["failed"])
    except releases.ReleaseHold as e:
        print(f"releases go first: {e}; {cfg['base']} is red and is NOT reverted until it has ended", file=sys.stderr)
        row.update(decision="wait", reasons=[str(e)] + row["reasons"])
        return row
    if kind == "moved":
        row.update(decision="wait", reasons=[why])
    elif not numbers:
        what = "so the bot does not revert; fix it by hand" if kind == "plan" else \
            f"so the freeze no longer applies to a PR with the label {cfg['unblock_label']}; fix it by hand"
        row.update(decision="report", reasons=[why + ", " + what] + row["reasons"])
        row["issue"] = alert(forge, cfg, head, row["reasons"], write_failed=kind == "write")
    else:
        row["pr"] = numbers[-1]
        row["prs"] = numbers
    return row


def main(forge, cfg, dry_run):
    try:
        row = run(forge, cfg, dry_run)
    except Exception as e:
        print(f"error: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    print(json.dumps(row))
    return 1 if row["decision"] == "report" and not row.get("issue") else 0   # an open issue is the signal
