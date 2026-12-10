"""Multi-tenant issues answer the 'Tenant isolation' question.

The body needs a heading or line starting 'Tenant isolation' with a non-empty answer, on the same
line after a colon or dash, or in the text below. Label from params 'tenant_label'.
"""
import re

from ..api import Result, Status

COMMENT = re.compile(r"<!--.*?(?:-->|$)", re.S)
PLACEHOLDER = re.compile(r"^(?:tbd|todo|tba|fixme|n/?a|none|xxx)\b|^[\W_]*$", re.I)
START = re.compile(r"^\s*(?:#+\s*)?Tenant isolation\b[\s:\-–—*]*(?P<rest>.*)$", re.I)


class Tenant:
    id = "ready.tenant"
    stage = "ready"
    owner = "compliance"
    events = frozenset({"stage-move", "local"})
    requires = frozenset({"issue"})

    def run(self, ctx):
        if not ctx.issue:
            return Result(self.id, Status.SKIP, ("no issue in context",))
        i = ctx.issue
        label = ctx.config.params(self.id).get("tenant_label", "area:multi-tenant")
        ev = f"issue #{i.get('number')}"
        if label not in (i.get("labels") or []):
            return Result(self.id, Status.SKIP, (f"issue does not have the label {label}",), ev)
        lines = COMMENT.sub("", i.get("body") or "").splitlines()
        for n, ln in enumerate(lines):
            m = START.match(ln)
            if not m:
                continue
            if not PLACEHOLDER.search(m.group("rest").strip()):
                return Result(self.id, Status.PASS, evidence=ev)
            for nxt in lines[n + 1:]:
                if nxt.lstrip().startswith("#"):
                    break
                if not PLACEHOLDER.search(nxt.strip()):
                    return Result(self.id, Status.PASS, evidence=ev)
            return Result(self.id, Status.FAIL, ("answer 'Tenant isolation': say how one tenant is kept from another's data",), ev)
        return Result(self.id, Status.FAIL, (f"issue has {label} but no 'Tenant isolation' heading or line; add it with an answer",), ev)


CHECKS = [Tenant()]
