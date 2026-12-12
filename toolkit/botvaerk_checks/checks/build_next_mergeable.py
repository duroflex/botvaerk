"""A PR to the default branch can still be synced into the integration branch (`next`) later.

GitHub's merges API (what the next flow's sync uses) does not follow renames: when `main` renames or deletes a file
that `next` changed since it last took `main`, merging `main` into `next` answers 409 and blocks the whole queue.
This check looks ahead, read-only, with two REST calls: the PR's files (with `previous_filename` for renames) and
the files `next` changed since it last took main (compare `main...next`).
  FAIL  the PR renames or deletes a path that `next` changed, or modifies a path that `next` renamed away or deleted
        (the same 409). Fix: land the change on `next` through a normal PR first (or move next's change), or leave
        that file out of this PR.
  WARN  the PR modifies a file that `next` also changed (possible content conflict, git usually merges it); both
        sides add the same path (add/add conflict); the compare hit GitHub's 300-file cap, so the check may be incomplete.
Params: `integration_branch` (absent = PASS: no integration branch configured, nothing to check), `default_branch`
(default "main"). Applies only to a PR whose base is the default branch and whose head is not the integration branch.
Config is read from the trusted root only. Needs the GitHub context (the compare); it SKIPs without it (or when the
integration branch does not exist).
"""
from ..api import Result, Status

COMPARE_CAP = 300  # GitHub returns at most 300 files for a compare


def _paths(f):
    return [p for p in (f.get("filename"), f.get("previous_filename")) if p]


def _short(items, n=5):
    items = sorted(items)
    return ", ".join(items[:n]) + (f" and {len(items) - n} more" if len(items) > n else "")


class NextMergeable:
    id = "build.next-mergeable"
    stage = "build"
    owner = "developer"
    events = frozenset({"pr"})
    requires = frozenset({"pr", "pr_file_changes", "compare_files"})

    def run(self, ctx):
        params = ctx.config.params(self.id)
        integ = params.get("integration_branch")
        default = params.get("default_branch", "main")
        if integ is None:
            return Result(self.id, Status.PASS, evidence="no integration_branch configured, nothing to check")
        if not isinstance(integ, str) or not integ or not isinstance(default, str) or not default:
            return Result(self.id, Status.FAIL, ("integration_branch and default_branch must be non-empty branch names",))
        if not ctx.pr:
            return Result(self.id, Status.SKIP, ("no pull request in context",))
        base, head = ctx.pr.get("base_ref", ""), ctx.pr.get("head_ref", "")
        if base != default or head == integ:
            return Result(self.id, Status.PASS,
                          evidence=f"base '{base}' head '{head}': not a PR to '{default}' from a feature branch, nothing to check")
        theirs = ctx.compare_files(default, integ)
        if theirs is None:
            return Result(self.id, Status.SKIP, (f"cannot read {default}...{integ} (no GitHub context or no branch '{integ}')",))
        mine = ctx.pr_file_changes
        touched = {p for f in theirs for p in _paths(f)}
        gone = {p for f in theirs if f.get("status") in ("renamed", "removed") for p in _paths(f)}
        broken = {p for f in mine if f.get("status") in ("renamed", "removed")
                  for p in ([f.get("previous_filename")] if f.get("status") == "renamed" else [f["filename"]])
                  if p in touched}
        # the PR modifies a path that next renamed away or deleted: merging main into next answers 409 the same way
        broken |= {f["filename"] for f in mine
                   if f.get("status") not in ("renamed", "removed", "added") and f["filename"] in gone}
        broken = sorted(broken)
        edited = sorted({f["filename"] for f in mine
                         if f.get("status") not in ("renamed", "removed", "added") and f["filename"] in touched}
                        - set(broken))
        both_added = sorted({f["filename"] for f in mine if f.get("status") == "added" and f["filename"] in touched})
        capped = len(theirs) >= COMPARE_CAP
        note = f", {integ} side may be incomplete (>= {COMPARE_CAP} files)" if capped else ""
        evidence = (f"{len(mine)} PR files, {len(theirs)} files changed on {integ}, {len(broken)} renamed/deleted, "
                    f"{len(edited)} edited, {len(both_added)} added on both{note}")
        if broken:
            return Result(self.id, Status.FAIL,
                          (f"this PR renames or deletes {_short(broken)}, which '{integ}' changed since it last took "
                           f"'{default}'. GitHub's merges API does not follow renames, so the next sync of '{default}' "
                           f"into '{integ}' would answer 409 and block the whole queue. Fix: land the change on "
                           f"'{integ}' first through a normal PR (or move the change on '{integ}'), or leave that file out "
                           f"of this PR.",), evidence)
        warns = []
        if edited:
            warns.append(f"this PR modifies {_short(edited)}, which '{integ}' also changed: the next sync of "
                         f"'{default}' into '{integ}' may conflict on content")
        if both_added:
            warns.append(f"this PR and '{integ}' both add {_short(both_added)}: the next sync of '{default}' into "
                         f"'{integ}' will conflict (add/add)")
        if capped:
            warns.append(f"'{integ}' changed {COMPARE_CAP} or more files, GitHub's compare shows at most {COMPARE_CAP}, "
                         f"so this check may have missed a rename or delete")
        if warns:
            return Result(self.id, Status.WARN, tuple(warns), evidence)
        return Result(self.id, Status.PASS, evidence=evidence)


CHECKS = [NextMergeable()]
