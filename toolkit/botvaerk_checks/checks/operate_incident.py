"""An incident issue carries its report: impact, timeline, root cause, regression test link, follow-ups.

Applies when the issue has label 'incident'. Reads the issue body and comments; follow-ups must be #N
references labelled source:operate.
"""
import re

from ..api import Result, Status

LINK = re.compile(r"https?://[^\s/]+\.\S+|#\d+|[\w./-]*[\w-]\.\w{1,6}\b")


def field(text, *names):
    for n in names:
        m = re.search(r"^\W*%s\b[^:\n]*:[ \t]*(.*)$" % n, text, re.I | re.M)
        if m:
            out = [m.group(1)]
            for line in text[m.end():].lstrip("\n").splitlines():
                if not line.strip() or re.match(r"^(#|\W*[A-Z][\w /-]*:)", line):
                    break
                out.append(line)
            return "\n".join(out).strip()
    return None


class Incident:
    id = "operate.incident"
    stage = "operate"
    owner = "sre"
    events = frozenset({"pr", "stage-move", "local"})
    requires = frozenset({"issue"})

    def run(self, ctx):
        issue = ctx.issue or {}
        labels = [l if isinstance(l, str) else l.get("name", "") for l in issue.get("labels", [])] + list(ctx.labels)
        if "incident" not in labels:
            return Result(self.id, Status.SKIP, ("issue is not labelled 'incident'",))
        text = "\n".join([issue.get("body") or ""] + [c.get("body") or "" for c in ctx.comments])
        errs = []
        for label, names in (("Impact", ("Impact",)), ("Timeline", ("Timeline",)),
                             ("Root cause", ("Root cause", "Cause and contributing factors"))):
            if not field(text, *names):
                errs.append(f"add a '{label}:' field with content to the incident report")
        reg = field(text, "Regression test")
        if not reg or not LINK.search(reg):
            errs.append("add a 'Regression test:' field with a link to the test")
        fu = field(text, "Follow-ups")
        if not fu:
            errs.append("add a 'Follow-ups:' field with #N references")
        else:
            if not re.search(r"#\d+", fu):
                errs.append("'Follow-ups' must list issues as #N")
            if "source:operate" not in fu:
                errs.append("label the follow-ups 'source:operate' and say so on the Follow-ups line")
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs), f"issue #{issue.get('number', '?')}")


CHECKS = [Incident()]
