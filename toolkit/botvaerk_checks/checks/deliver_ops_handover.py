"""An 'Ops hand-over' section exists and names what to watch, the SLO, the runbook and the records updated."""
import re

from ..api import Result, Status

SECTION = re.compile(r"^(#{1,6})\s*Ops hand-?over\b.*$", re.I | re.M)


def section(text):
    m = SECTION.search(text or "")
    if not m:
        return None
    rest = text[m.end():]
    nxt = re.search(r"^#{1,%d}\s" % len(m.group(1)), rest, re.M)
    return (rest[:nxt.start()] if nxt else rest).strip()


def has(body, key):
    return re.search(r"^\W*%s\b[^:\n]*:[ \t]*\S" % re.escape(key), body, re.I | re.M) is not None


class OpsHandover:
    id = "deliver.ops-handover"
    stage = "deliver"
    owner = "sre"
    events = frozenset({"pr", "release", "local"})
    requires = frozenset()

    def run(self, ctx):
        sources = [(c.get("body"), c.get("url") or "comment") for c in reversed(ctx.comments)]
        if ctx.pr:
            sources.append((ctx.pr.get("body"), "PR body"))
        for text, where in sources:
            body = section(text)
            if body is None:
                continue
            if not body:
                return Result(self.id, Status.FAIL, ("the 'Ops hand-over' section is empty",), where)
            keys = {"watch": "What to watch", "SLO": "SLO", "runbook": "Runbook", "records": "Records updated"}
            errs = tuple(f"'Ops hand-over' must name {k}: add a '{label}:' line with content" for k, label in keys.items() if not has(body, label))
            return Result(self.id, Status.FAIL if errs else Status.PASS, errs, where)
        msg = "no 'Ops hand-over' section in comments or PR body; write one"
        if ctx.pr or ctx.issue or ctx.comments:
            return Result(self.id, Status.FAIL, (msg,))
        return Result(self.id, Status.SKIP, (f"nothing to check yet: {msg}",))


CHECKS = [OpsHandover()]
