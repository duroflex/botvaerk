"""AI-area issues carry a guardrail record naming all six layers.

Each layer line is marked 'done' or 'considered and not done' with a reason. The record may be in
the issue body or any comment. Areas come from params 'ai_areas' (default ["area:ai"]).
"""
import re

from ..api import Result, Status

LAYERS = ["input guards", "tool gate", "limits", "output guards", "human approval", "evals"]
NOT_DONE = re.compile(r"considered and not done\W*(?P<why>.*)$", re.I)
DONE = re.compile(r"(?<![\w-])done\b", re.I)


class Guardrails:
    id = "ready.guardrails"
    stage = "ready"
    events = frozenset({"stage-move", "local"})
    requires = frozenset({"issue"})

    def run(self, ctx):
        if not ctx.issue:
            return Result(self.id, Status.SKIP, ("no issue in context",))
        i = ctx.issue
        areas = ctx.config.params(self.id).get("ai_areas", ["area:ai"])
        hit = [lb for lb in i.get("labels") or [] if lb in areas]
        ev = f"issue #{i.get('number')}"
        if not hit:
            return Result(self.id, Status.SKIP, (f"issue has none of the AI areas {', '.join(areas)}",), ev)
        text = "\n".join([i.get("body") or ""] + [c.get("body") or "" for c in ctx.comments])
        lines = text.splitlines()
        errs = []
        for layer in LAYERS:
            found = [ln for ln in lines if layer in ln.lower()]
            if not found:
                errs.append(f"guardrail record is missing the layer '{layer}'")
                continue
            if not any(self._ok(ln) for ln in found):
                errs.append(f"mark '{layer}' as 'done' or 'considered and not done: <reason>'")
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs), ev)

    @staticmethod
    def _ok(line):
        m = NOT_DONE.search(line)
        if m:
            return bool(m.group("why").strip())
        return bool(DONE.search(line))


CHECKS = [Guardrails()]
