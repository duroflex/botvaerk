"""The QA report lists the bugs it found as #N references, or says none.

Reads the latest comment containing a 'QA report' heading. Its 'Bugs found' line (inline or as a
bullet list below it) must be 'none' or only '#N' entries.
"""
import re

from ..api import Result, Status

QA = re.compile(r"^#{1,6}\s*QA report\b", re.I | re.M)
HEAD = re.compile(r"^\W*Bugs found\b[^:\n]*:?[ \t]*(.*)$", re.I | re.M)
REF = re.compile(r"^#\d+$")


def entries(text):
    m = HEAD.search(text)
    if not m:
        return None
    items = [m.group(1)]
    for line in text[m.end():].lstrip("\n").splitlines():
        if not re.match(r"^\s*[-*]\s+", line):
            break
        items.append(re.sub(r"^\s*[-*]\s+", "", line))
    parts = [p for i in items for p in re.split(r"[,\s]+", i.strip()) if p]
    return [p.strip("*_`.;") for p in parts]


class BugsLinked:
    id = "validate.bugs-linked"
    stage = "validate"
    owner = "qa"
    events = frozenset({"pr", "stage-move", "local"})
    requires = frozenset({"comments"})

    def run(self, ctx):
        reports = [c for c in ctx.comments if QA.search(c.get("body") or "")]
        if not reports:
            return Result(self.id, Status.SKIP, ("no QA report comment yet",))
        c = reports[-1]
        items = entries(c["body"])
        where = c.get("url") or "latest QA report comment"
        if items is None:
            return Result(self.id, Status.FAIL, ("add a 'Bugs found' line to the QA report, with #N references or 'none'",), where)
        if items and items[0].lower() == "none":
            refs = [i for i in items[1:] if re.search(r"#\d+", i)]
            if refs:
                return Result(self.id, Status.FAIL, (f"'Bugs found' says none but also lists {', '.join(refs)}; write 'none' or list the bugs, not both",), where)
            return Result(self.id, Status.PASS, evidence=f"{where}: none")
        if not items:
            return Result(self.id, Status.FAIL, ("'Bugs found' is empty; list #N references or write 'none'",), where)
        bad = [i for i in items if not REF.match(i)]
        errs = tuple(f"'Bugs found' entry '{b}' is not a #N reference; file the bug and link it as #N" for b in bad)
        return Result(self.id, Status.FAIL if errs else Status.PASS, errs, f"{where}: {len(items)} entries")


CHECKS = [BugsLinked()]
