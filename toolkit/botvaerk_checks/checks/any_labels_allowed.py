"""The PR and its linked issue carry only labels on the allowed list `.botvaerk/labels.json` (read from the trusted base).

A label exists only where a check or bot reads it. A project opts in by adding the file; without it the check SKIPs.
A PR that changes the file also has its own copy validated (errors only; labels are still judged by the base), so a
broken list cannot merge and then fail every later PR.
"""
from ..api import Result, Status
from ..lib import labels as lib


class LabelsAllowed:
    id = "any.labels-allowed"
    stage = "any"
    owner = "flow"
    events = frozenset({"pr", "local"})
    requires = frozenset({"pr", "changed_files"})

    def run(self, ctx):
        if not ctx.pr:
            return Result(self.id, Status.SKIP, ("no pull request in context",))
        own_errors = []
        if lib.PATH in (ctx.changed_files or []):
            own = ctx.read(lib.PATH)  # None: the PR deletes it, which opts the project out
            if own is not None:
                own_errors = [f"this PR's copy: {e}" for e in lib.parse(own)[1]]
        text = getattr(ctx, "trusted_read", ctx.read)(lib.PATH)
        if text is None:
            if own_errors:
                return Result(self.id, Status.FAIL, tuple(own_errors), lib.PATH)
            return Result(self.id, Status.SKIP, (f"no {lib.PATH} at the base: this project has not opted in",))
        entries, errors = lib.parse(text)
        if errors:
            return Result(self.id, Status.FAIL, tuple(errors + own_errors), lib.PATH)
        bad = []
        for where, item in (("the PR", ctx.pr), (f"issue #{(ctx.issue or {}).get('number')}", ctx.issue)):
            bad += [(lb, where) for lb in (item or {}).get("labels") or [] if not lib.is_allowed(lb, entries)]
        if not bad and not own_errors:
            return Result(self.id, Status.PASS, evidence=f"{len(entries)} allowed labels")
        return Result(self.id, Status.FAIL, tuple(own_errors) + tuple(
            f"label {lb} on {w} is not allowed: remove it, or add it to {lib.PATH} with its reader (a protected-path change the owner merges)"
            for lb, w in bad), f"{len(bad)} label(s) not on the list" if bad else lib.PATH)


CHECKS = [LabelsAllowed()]
