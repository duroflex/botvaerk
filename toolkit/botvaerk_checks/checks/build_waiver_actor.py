"""A waiver label on the PR or its linked issue was set by an allowed actor.

Params: labels (default ["gate:waived"], prefix match, so gate:waived:<check> counts) and
owners (default the repo owner login). Reads the issue events: for each waiver label that is
on the PR or issue, the LATEST "labeled" event per thread must be by an owner; a label that was
removed and re-added by someone else fails, and so does a label with no event.

Known gap: an agent that acts with the owner's own token looks like the owner in the events.
Only a separate bot identity for agents closes this; this check cannot.
"""
from ..api import Result, Status


class WaiverActor:
    id = "build.waiver-actor"
    stage = "build"
    owner = "developer"
    events = frozenset({"pr"})  # labels and events exist only on GitHub
    requires = frozenset({"labels", "label_events"})

    def run(self, ctx):
        params = ctx.config.params(self.id)
        prefixes = tuple(params.get("labels") or ["gate:waived"])
        repo_owner = (ctx.repo or "").split("/")[0]
        owners = {o.casefold() for o in (params.get("owners") or ([repo_owner] if repo_owner else [])) if isinstance(o, str)}
        present = list(dict.fromkeys(l for l in [*(ctx.labels or []), *((ctx.pr or {}).get("labels") or [])] if l.startswith(prefixes)))
        if not present:
            return Result(self.id, Status.PASS, evidence="no waiver label")
        findings, seen = [], []
        for label in present:
            last = {}  # thread number (None when unknown) -> latest event for this label
            for ev in ctx.label_events or []:
                if ev.get("label") == label:
                    last[ev.get("number")] = ev
            live = [e for e in last.values() if e.get("action", "labeled") == "labeled"]
            if not live:
                findings.append(f"waiver label {label} has no 'labeled' event, so who set it is unknown; ask an owner ({', '.join(sorted(owners)) or 'none configured'}) to set it again")
            for e in live:
                actor = e.get("actor") or ""
                seen.append(f"{label} by {actor}")
                if actor.casefold() not in owners:
                    findings.append(f"waiver label {label} was set by {actor or 'unknown'}, not by an owner ({', '.join(sorted(owners)) or 'none configured'}); an owner must set it")
        if findings:
            return Result(self.id, Status.FAIL, tuple(findings), "; ".join(seen))
        return Result(self.id, Status.PASS, evidence="; ".join(seen))


CHECKS = [WaiverActor()]
