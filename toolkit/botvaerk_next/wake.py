"""Wake the queue that waited for the base branch (#418).

The queue answers `wait` while base is still being checked or is red, and nothing else starts it again when the checks end:
runs the bot dispatches with GITHUB_TOKEN fire no `workflow_run`. So a queue run that holds a ready PR back leaves a marker,
and the watch run that finds base settled, or no longer frozen while its checks run (the freeze timed out; a revert-commit head
wakes at once), dispatches the caller workflow once and removes the marker. Not while the watch has a failed run to re-run.

The marker is the branch `next-bot/queue-waiting/<base>`: it needs only the `contents: write` the jobs already hold (a commit
status would need `statuses: write` in every caller), it costs no label, and no run starts from a ref made with GITHUB_TOKEN.
A marker error never fails a run: it is printed, and a marker that stays is tried again by the next watch run.
"""
import sys

import botvaerk_merge_bot as bot
from botvaerk_forge import ForgeError

from .common import WORKFLOW_RE

MARKER_PREFIX = "next-bot/queue-waiting/"


def waiting(forge, cfg):
    name = MARKER_PREFIX + cfg["base"]
    return name in forge.list_branches(name)


def mark(forge, cfg, held):
    """Queue: `held` = a ready PR waits for base, so set the marker; else remove it (nothing to wake for)."""
    name = MARKER_PREFIX + cfg["base"]
    try:
        if waiting(forge, cfg) == held:
            return
        if held:
            forge.create_branch(name, forge.branch_sha(cfg["base"]))
        else:
            forge.delete_branch(name)
    except ForgeError as e:
        print(f"warning: could not {'set' if held else 'remove'} the queue-waiting marker {bot.code(name)}: {bot.code(e, 200)}",
              file=sys.stderr)


def wake(forge, cfg, free=None):
    """Watch, base settled: start the caller workflow (no inputs: queue and watch) if the queue waits. The dispatch goes to
    the default branch (= base in trunk mode), the only ref the callers accept. The marker is removed only after it.
    `free` (checks still running) is asked only when the queue waits: wake only if it says base is no longer frozen (#420)."""
    try:
        if not waiting(forge, cfg) or (free and not free()):
            return
        caller = cfg["workflow_ref"].split("@")[0].rsplit("/", 1)[-1]   # owner/repo/.github/workflows/x.yml@ref -> x.yml
        if not WORKFLOW_RE.fullmatch(caller):
            print("warning: the queue waits but GITHUB_WORKFLOW_REF names no caller workflow; not woken", file=sys.stderr)
            return
        forge.dispatch_workflow(caller, forge.default_branch())
        print(f"woke the queue: dispatched {caller}", file=sys.stderr)
        forge.delete_branch(MARKER_PREFIX + cfg["base"])
    except ForgeError as e:
        print(f"warning: waking the queue failed, the next watch run tries again: {bot.code(e, 200)}", file=sys.stderr)
