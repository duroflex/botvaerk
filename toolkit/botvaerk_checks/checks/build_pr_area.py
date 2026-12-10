"""The PR carries the same 'area:' label as the linked issue."""
from ..api import Result, Status


def areas(labels):
    return {l for l in labels or [] if l.startswith("area:")}


class PrArea:
    id = "build.pr-area"
    stage = "build"
    owner = "flow"
    events = frozenset({"pr", "local"})
    requires = frozenset({"pr", "issue"})

    def run(self, ctx):
        if not ctx.pr:
            return Result(self.id, Status.SKIP, ("no pull request in context",))
        if not ctx.issue:
            return Result(self.id, Status.SKIP, ("no linked issue in context",))
        want = areas(ctx.issue.get("labels"))
        if not want:
            return Result(self.id, Status.SKIP, (f"issue #{ctx.issue.get('number')} has no area label",))
        have = areas(ctx.pr.get("labels"))
        if len(have) > 1:
            return Result(self.id, Status.FAIL, (f"the PR carries several area labels ({', '.join(sorted(have))}); keep exactly one",), f"PR labels {sorted(have)}")
        if want <= have:
            return Result(self.id, Status.PASS, evidence=f"labels {sorted(have)}")
        missing = ", ".join(sorted(want - have))
        return Result(self.id, Status.FAIL, (f"add the label {missing} to the PR to match issue #{ctx.issue.get('number')}",), f"PR labels {sorted(have)}")


CHECKS = [PrArea()]
