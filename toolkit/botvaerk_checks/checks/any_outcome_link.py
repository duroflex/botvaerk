"""The issue's parent is the outcome it names.

An 'Outcome: #N' line in the body or an 'outcome:<N>' label means issue.parent must be N.
"""
import re

from ..api import Result, Status

LINE = re.compile(r"^\s*Outcome:\s*#(\d+)\b", re.I | re.M)


class OutcomeLink:
    id = "any.outcome-link"
    stage = "any"
    owner = "flow"
    events = frozenset({"stage-move", "weekly", "local"})
    requires = frozenset({"issue"})

    def run(self, ctx):
        if not ctx.issue:
            return Result(self.id, Status.SKIP, ("no issue in context",))
        i = ctx.issue
        named = set(LINE.findall(i.get("body") or ""))
        for lb in i.get("labels") or []:
            if lb.lower().startswith("outcome:") and lb[8:].strip().isdigit():
                named.add(lb[8:].strip())
        ev = f"issue #{i.get('number')}"
        if not named:
            return Result(self.id, Status.SKIP, ("issue names no outcome (no 'Outcome: #N' line or 'outcome:<N>' label)",), ev)
        errs = []
        if len(named) > 1:
            errs.append(f"issue names several outcomes ({', '.join('#' + n for n in sorted(named))}); name exactly one")
        else:
            n = next(iter(named))
            if str(i.get("parent")) != n:
                errs.append(f"issue names outcome #{n} but its parent is {('#%s' % i['parent']) if i.get('parent') else 'not set'}; set the parent to #{n}")
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs), ev)


CHECKS = [OutcomeLink()]
