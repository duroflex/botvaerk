"""The PR stays in one area, unless its body has an `Area override: <reason>` line.

An area is the CODEOWNERS rule that owns a file. Comment headers `# area: <name>` in CODEOWNERS name the area of
the rules below them (until the next header), so several rules can form one area; a rule outside any header is its
own area, named by its pattern. An area whose header ends in `(shared)` never counts, so a PR in one area plus
shared files passes, and so does a PR in shared areas only. Files without an owner are left to build.codeowners-complete. The labels `area:*`
are no longer read. CODEOWNERS (rules and area headers) is read from the trusted base only, so a PR cannot redraw its
own areas; files the base rules do not own are ignored. SKIPs without a CODEOWNERS file at the base.
"""
import re

from ..api import Result, Status
from ..lib import codeowners as co

OVERRIDE = re.compile(r"^[ \t]*Area override:[ \t]*(\S.*?)[ \t]*$", re.IGNORECASE | re.MULTILINE)


class PrArea:
    id = "build.pr-area"
    stage = "build"
    owner = "flow"
    events = frozenset({"pr", "local"})
    requires = frozenset({"pr", "changed_files"})

    def run(self, ctx):
        if not ctx.pr:
            return Result(self.id, Status.SKIP, ("no pull request in context",))
        path, text = co.locate(getattr(ctx, "trusted_read", ctx.read))
        if path is None:
            return Result(self.id, Status.SKIP, ("no CODEOWNERS file at the trusted base, so there are no areas",))
        rules = co.parse(text)
        shared = co.shared_areas(text)
        areas, common = {}, set()
        for f in co.touched_paths(getattr(ctx, "pr_file_changes", None), ctx.changed_files):
            area = co.area_of(rules, f)
            if area in shared:
                common.add(area)
            elif area:
                areas.setdefault(area, []).append(f)
        evidence = f"areas {sorted(areas)}" + (f", shared {sorted(common)}" if common else "")
        if len(areas) <= 1:
            return Result(self.id, Status.PASS, evidence=evidence)
        listing = "; ".join(f"{a}: {', '.join(fs[:5])}{' ...' if len(fs) > 5 else ''}" for a, fs in sorted(areas.items()))
        override = OVERRIDE.search(ctx.pr.get("body") or "")
        if override:
            return Result(self.id, Status.PASS, evidence=f"{evidence}, override: {override.group(1)}")
        return Result(self.id, Status.FAIL, (f"the PR spans {len(areas)} areas ({listing}); split it per area, or add a line 'Area override: <reason>' to the PR body",), evidence)


CHECKS = [PrArea()]
