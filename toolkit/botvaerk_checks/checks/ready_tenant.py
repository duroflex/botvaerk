"""Multi-tenant issues answer the 'Tenant isolation' question.

The body needs a heading or line starting 'Tenant isolation' with a non-empty answer, on the same
line after a colon or dash, or in the text below. An issue is multi-tenant when its body declares it
(`Areas: multi-tenant`, see lib/declared.py; name from params 'tenant_area').
"""
import re

from ..api import Result, Status
from ..lib import declared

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
        area = declared.name(ctx.config.params(self.id).get("tenant_area", "multi-tenant"))
        ev = f"issue #{i.get('number')}"
        if area not in declared.areas(i.get("body")):
            return Result(self.id, Status.SKIP, (f"issue does not declare the area {area} (a body line 'Areas: {area}')",), ev)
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
        return Result(self.id, Status.FAIL, (f"issue declares {area} but has no 'Tenant isolation' heading or line; add it with an answer",), ev)


CHECKS = [Tenant()]
