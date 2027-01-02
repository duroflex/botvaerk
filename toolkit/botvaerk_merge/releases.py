"""Releases go first (`release_workflows`, toolkit/docs/trunk-flow.md): while a release run is not finished, the merge bot
starts no merge group and does not move the base branch. A release that checks later that base is still the commit it
started from would otherwise fail.

Run names and branch names are untrusted data: only the run id and a listed file name are printed. An API error raises:
whatever cannot be read does not land.
"""
import sys

from botvaerk_forge import ci
from .common import age_minutes, started, workflow_file

# in the order a run passes them, so one that moves on between two requests shows up in a later one
ACTIVE = ("requested", "pending", "waiting", "queued", "in_progress")


class ReleaseHold(Exception):
    """A release run is in progress: stop before a new group or a write to base. The message is the row's reason."""


def running(forge, cfg):
    """Why the bot holds (`release run <id> of <file> is in progress`), or None. Always None with no `release_workflows`.
    A run of another repository (a fork) does not count. A run older than `release_wait_max_minutes` is ignored with a
    warning; one whose start cannot be read counts."""
    names = cfg["release_workflows"]
    if not names:
        return None
    stale = []
    for status in ACTIVE:
        for run in forge.list_runs(status):
            name = workflow_file(run)
            if name not in names or (run.get("head_repository") or {}).get("full_name", forge.repo) != forge.repo:
                continue
            age = age_minutes(cfg, started(run))
            if age is not None and age > cfg["release_wait_max_minutes"]:
                stale.append((run.get("id"), name))
                continue
            return f"release run {run.get('id')} of {name} is in progress"
    for run_id, name in dict.fromkeys(stale):
        ci.warning(f"release run {run_id} of {name} is older than {cfg['release_wait_max_minutes']} minutes "
                   "(release_wait_max_minutes) and no longer holds the merge bot: cancel it if it is stuck", file=sys.stderr)
    return None


def check(forge, cfg):
    """Raise ReleaseHold while a release run is in progress."""
    why = running(forge, cfg)
    if why:
        raise ReleaseHold(why)
