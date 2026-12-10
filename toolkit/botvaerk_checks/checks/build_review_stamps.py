"""The issue carries a '### Security check' and a '### Compliance check' comment, each with a PASS or FAIL line."""
import re

from ..api import Result, Status

STAMPS = ("Security check", "Compliance check")
VERDICT = re.compile(r"^[ \t]*(?:[-*][ \t]+)?\**(PASS|FAIL)\**[ \t]*(?:[:\-\u2013\u2014.][^\n]*)?$", re.M)


def verdict(comments, name):
    """Return the last verdict (PASS/FAIL) under the heading, or None."""
    found = None
    for c in comments:
        parts = re.split(r"^###\s+", c.get("body") or "", flags=re.M)[1:]
        for p in parts:
            head, _, rest = p.partition("\n")
            if head.strip().lower() == name.lower():
                m = VERDICT.findall(rest.split("\n###", 1)[0])
                if m:
                    found = m[-1]
    return found


class ReviewStamps:
    id = "build.review-stamps"
    stage = "build"
    owner = "compliance"
    events = frozenset({"pr", "local"})
    requires = frozenset({"pr", "comments"})

    def run(self, ctx):
        if not ctx.pr:
            return Result(self.id, Status.SKIP, ("no pull request in context",))
        errs, seen = [], []
        for name in STAMPS:
            v = verdict(ctx.comments, name)
            seen.append(f"{name}: {v}")
            if v is None:
                errs.append(f"post a '### {name}' comment with a PASS or FAIL line")
            elif v == "FAIL":
                errs.append(f"the {name} says FAIL; fix the findings and post a new '### {name}' with PASS")
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs), "; ".join(seen))


CHECKS = [ReviewStamps()]
