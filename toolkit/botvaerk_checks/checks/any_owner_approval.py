"""An owner gate's yes link points at a real approving comment written by the owner.

Reads each gate comment on an owner gate (same owner_gates param as any.gate-comment), follows its
links to comments in the context, and requires one by the configured owner whose body is an approval
(param approve_words, default yes, approved, go, ok, godkendt).
"""
from ..api import Result, Status
from .any_gate_comment import DEFAULT_OWNER_GATES, HEAD, VERDICT, gate_comments, links, owner_gate

from urllib.parse import urlsplit

from .deliver_owner_yes import DEFAULT_WORDS, is_approval, revokes


def _key(url):
    u = urlsplit(url.strip())
    return (u.netloc.lower(), u.path.rstrip("/").lower(), u.query, u.fragment)


def find(comments, link):
    want = _key(link)
    for c in comments:
        url = c.get("url") or ""
        if url and _key(url) == want:
            return c
    return None


class OwnerApproval:
    id = "any.owner-approval"
    stage = "any"
    owner = "flow"
    events = frozenset({"stage-move", "local"})
    requires = frozenset({"comments"})

    def run(self, ctx):
        owner = ctx.config.owner
        if not owner:
            return Result(self.id, Status.SKIP, ("no owner in .botvaerk/config.json",))
        params = ctx.config.params(self.id)
        words = params.get("approve_words", DEFAULT_WORDS)
        entries = ctx.config.params("any.gate-comment").get("owner_gates", DEFAULT_OWNER_GATES)
        entries = params.get("owner_gates", entries)
        todo = []
        for c in gate_comments(ctx.comments):
            body = c.get("body") or ""
            h, v = HEAD.search(body), VERDICT.search(body)
            if owner_gate(h.group(1), h.group(2), entries) and v and v.group(1).upper() != "FAIL":
                todo.append((h.group(1), h.group(2), body))
        if not todo:
            return Result(self.id, Status.SKIP, ("no non-FAIL gate comment on an owner gate",))
        errs = []
        for frm, to, body in todo:
            ok = False
            for link in links(body):
                yes = find(ctx.comments, link)
                if yes is None:
                    continue
                if (yes.get("user") or "").lower() != owner.lower():
                    errs.append(f"Gate {frm} → {to} links {link}, written by {yes.get('user')}, not the owner {owner}")
                elif not is_approval(yes.get("body"), words) or any(
                        revokes(d.get("body")) for d in ctx.comments[ctx.comments.index(yes) + 1:]
                        if (d.get("user") or "").lower() == owner.lower()):
                    errs.append(f"Gate {frm} → {to} links {link}, which is not an approval ({', '.join(words)})")
                else:
                    ok = True
            if not ok and not any("Gate %s → %s" % (frm, to) in e for e in errs):
                errs.append(f"Gate {frm} → {to} links no comment by the owner {owner} in this issue; link the owner's yes")
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs), f"{len(todo)} owner gate(s), owner {owner}")


CHECKS = [OwnerApproval()]
