"""AI-area issues carry a guardrail record naming all six layers.

Each layer line is marked 'done' or 'considered and not done' with a reason. The record may be in
the issue body or any comment. An issue is AI work when its body declares one of the params 'ai_areas'
(default ["ai"]) on an `Areas:` line (lib/declared.py).
"""
import re

from ..api import Result, Status
from ..lib import declared

LAYERS = ["input guards", "tool gate", "limits", "output guards", "human approval", "evals"]
PLACEHOLDER = re.compile(r"^(?:tbd|todo|tba|fixme|n/?a|none|later|xxx)\b|^[\W_]*$", re.I)
SEP = r"[\s:\-\u2013\u2014*_`.)]*"


def _head(layer):
    return re.compile(r"^\s*(?:[-*+]|\d+[.)])?\s*[*_`]*" + re.escape(layer) + r"\b" + SEP + r"(?P<rest>.*)$", re.I)


HEADS = {layer: _head(layer) for layer in LAYERS}
NOT_DONE = re.compile(r"^considered and not done\b" + SEP + r"(?P<why>.*)$", re.I)
DONE = re.compile(r"^done\b", re.I)


class Guardrails:
    id = "ready.guardrails"
    stage = "ready"
    owner = "compliance"
    events = frozenset({"stage-move", "local"})
    requires = frozenset({"issue"})

    def run(self, ctx):
        if not ctx.issue:
            return Result(self.id, Status.SKIP, ("no issue in context",))
        i = ctx.issue
        areas = [declared.name(a) for a in ctx.config.params(self.id).get("ai_areas", ["ai"])]
        hit = declared.areas(i.get("body")) & set(areas)
        ev = f"issue #{i.get('number')}"
        if not hit:
            return Result(self.id, Status.SKIP, (f"issue declares none of the AI areas {', '.join(areas)} (a body line 'Areas: ...')",), ev)
        text = "\n".join([i.get("body") or ""] + [c.get("body") or "" for c in ctx.comments])
        lines = text.splitlines()
        errs = []
        for layer in LAYERS:
            found = [m.group("rest").strip() for m in map(HEADS[layer].match, lines) if m]
            if not found:
                errs.append(f"guardrail record is missing the layer '{layer}'")
                continue
            if not any(self._ok(ln) for ln in found):
                errs.append(f"mark '{layer}' as 'done' or 'considered and not done: <reason>'")
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs), ev)

    @staticmethod
    def _ok(rest):
        m = NOT_DONE.match(rest)
        if m:
            return not PLACEHOLDER.search(m.group("why").strip())
        return bool(DONE.match(rest))


CHECKS = [Guardrails()]
