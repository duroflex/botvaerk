"""A '### Review' comment exists and its reviewer is not the builder named in the 'Built by:' line."""
import re

from ..api import Result, Status

BUILT_BY = re.compile(r"^\s*Built by:\s*(.+?)\s*$", re.I | re.M)
REVIEWED_BY = re.compile(r"^\s*Reviewed by:\s*(.+?)\s*$", re.I | re.M)
HEADING = re.compile(r"^###\s+Review\s*$", re.I | re.M)


def norm(s):
    s = re.sub(r"\s*\([^)]*\)", "", s)
    return s.strip().lstrip("@").strip("*` ").lower()


class Review:
    id = "build.review"
    stage = "build"
    owner = "qa"
    events = frozenset({"pr", "local"})
    requires = frozenset({"pr", "comments"})

    def run(self, ctx):
        if not ctx.pr:
            return Result(self.id, Status.SKIP, ("no pull request in context",))
        built = [c for c in ctx.comments if BUILT_BY.search(c.get("body") or "")]
        builders = [norm(BUILT_BY.search(c["body"]).group(1)) for c in built]
        logins = {norm(c.get("user") or "") for c in built} - {""}
        if not builders:
            return Result(self.id, Status.SKIP, ("no 'Built by:' line to compare with; build.plan reports that",))
        reviews = [c for c in ctx.comments if HEADING.search(c.get("body") or "")]
        if not reviews:
            return Result(self.id, Status.FAIL, ("post a '### Review' comment from a fresh reviewer",), f"builder {builders[0]}")
        for c in reviews:
            m = REVIEWED_BY.search(c.get("body") or "")
            login = norm(c.get("user") or "")
            who = norm(m.group(1)) if m else login
            if not who or login in logins:
                continue
            if m and who in set(builders) | logins:
                continue
            if not m and who in logins:
                continue
            return Result(self.id, Status.PASS, evidence=f"reviewer {who}, builder {builders[0]}")
        return Result(self.id, Status.FAIL, ("the reviewer must differ from the builder; have a fresh agent post the '### Review' (with a 'Reviewed by:' line)",), f"builder {builders[0]}")


CHECKS = [Review()]
