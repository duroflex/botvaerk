"""Every gate comment is complete: verdict, an independent checker, and the owner's yes on owner gates.

Format (factory/references/gate.md): heading '### Gate: <From> → <To>  (#N)', a 'Verdict:' line and a
'Checked by: <hat>  (author was: <hat>)' line. Owner gates (param owner_gates, default new→ready,
ready→build, deliver; an entry matches 'from→to' or the destination stage) need a link to the owner's yes.
"""
import re

from ..api import Result, Status

HEAD = re.compile(r"^#{1,6}\s*Gate:\s*(.+?)\s*(?:→|->)\s*(.+?)\s*(?:\(#\d+\))?\s*$", re.I | re.M)
VERDICT = re.compile(r"^\s*Verdict:\s*\**\s*(PASS|CONCERNS|FAIL|WAIVED)\b", re.I | re.M)
CHECKED = re.compile(r"^\s*Checked by:\s*(.*?)\s*$", re.I | re.M)
AUTHOR = re.compile(r"\(\s*author was:\s*(.*?)\s*\)", re.I)
BUILT = re.compile(r"^\s*Built by:\s*(.*?)\s*$", re.I | re.M)
LINK = re.compile(r"https?://[^\s)>\]]+")
DEFAULT_OWNER_GATES = ["new→ready", "ready→build", "deliver"]


def norm(s):
    return re.sub(r"\s+", "", s.lower().replace("->", "→"))


def gate_comments(comments):
    return [c for c in comments if HEAD.search(c.get("body") or "")]


def owner_gate(frm, to, entries):
    keys = {norm(e) for e in entries}
    return f"{norm(frm)}→{norm(to)}" in keys or norm(to) in keys


def links(body):
    return [u.rstrip(".,;") for u in LINK.findall(body)]


class GateComment:
    id = "any.gate-comment"
    stage = "any"
    events = frozenset({"stage-move", "local"})
    requires = frozenset({"comments"})

    def run(self, ctx):
        gates = gate_comments(ctx.comments)
        if not gates:
            return Result(self.id, Status.SKIP, ("no gate comment on the issue",))
        owner_gates = ctx.config.params(self.id).get("owner_gates", DEFAULT_OWNER_GATES)
        errs = []
        for c in gates:
            body, where = c.get("body") or "", c.get("url") or f"comment by {c.get('user')}"
            head = HEAD.search(body)
            frm, to = head.group(1), head.group(2)
            v = VERDICT.search(body)
            verdict = v.group(1).upper() if v else None
            if not verdict:
                errs.append(f"Gate {frm} → {to} ({where}) has no 'Verdict:' line; add PASS, FAIL or WAIVED")
            cb = CHECKED.search(body)
            if not cb or not cb.group(1):
                errs.append(f"Gate {frm} → {to} ({where}) has no 'Checked by:' line; the checker must be a different hat than the builder")
            else:
                checker = AUTHOR.sub("", cb.group(1)).strip().lower()
                authors = {a.group(1).strip().lower() for a in [AUTHOR.search(cb.group(1))] if a}
                authors |= {m.strip().lower() for m in BUILT.findall(body)}
                authors.add((c.get("user") or "").lower())
                authors.discard("")
                if checker in authors:
                    errs.append(f"Gate {frm} → {to} ({where}) was checked by '{checker}', the same as the author; use a different hat")
            if verdict in ("PASS", "CONCERNS", "WAIVED") and owner_gate(frm, to, owner_gates) and not links(body):
                errs.append(f"Gate {frm} → {to} ({where}) is an owner gate; link the owner's yes comment")
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs), f"{len(gates)} gate comment(s)")


CHECKS = [GateComment()]
