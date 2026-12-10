"""A recent 'SLO review' comment exists (weekly).

Params: max_age_days (default 31), today (ISO date, overrides date.today(), for tests). Skipped when the
profile has no bullets under 'SLOs'.
"""
import re
from datetime import date

from ..api import Result, Status

REVIEW = re.compile(r"^#{1,6}\s*SLO review\b", re.I | re.M)


class SloReview:
    id = "operate.slo-review"
    stage = "operate"
    owner = "sre"
    events = frozenset({"weekly", "local"})
    requires = frozenset({"comments", "profile"})

    def run(self, ctx):
        if not ctx.profile.bullets("SLOs"):
            return Result(self.id, Status.SKIP, ("profile lists no SLOs, so there is nothing to review",))
        p = ctx.config.params(self.id)
        max_age = int(p.get("max_age_days", 31))
        today = date.fromisoformat(p["today"]) if p.get("today") else date.today()
        dates = []
        for c in ctx.comments:
            if REVIEW.search(c.get("body") or ""):
                try:
                    dates.append(date.fromisoformat((c.get("created_at") or "")[:10]))
                except ValueError:
                    pass
        if not dates:
            return Result(self.id, Status.FAIL, ("no 'SLO review' comment found; write the SLO review",), "0 reviews")
        age = (today - max(dates)).days
        if age < 0:
            return Result(self.id, Status.FAIL, (f"the SLO review is dated {max(dates)}, in the future; date it when it was written",), f"latest {max(dates)}")
        if age > max_age:
            return Result(self.id, Status.FAIL, (f"the last SLO review is {age} days old (max {max_age}); write a new one",), f"latest {max(dates)}")
        return Result(self.id, Status.PASS, evidence=f"latest {max(dates)}, {age} days old")


CHECKS = [SloReview()]
