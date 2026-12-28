"""The change stays in the area claimed in this worktree, plus shared areas.

Runs locally only (`areas claim <area>` sets the claim). FAILs when a changed file is owned by another area that is
not shared. Files without an owner are left to build.codeowners-complete. CODEOWNERS is read from the trusted base
only. SKIPs without a claim, or without a CODEOWNERS file at the base.
"""
from ..api import Result, Status
from ..lib import codeowners as co


class AreaClaim:
    id = "build.area-claim"
    stage = "build"
    owner = "flow"
    events = frozenset({"local"})
    requires = frozenset({"changed_files"})

    def run(self, ctx):
        claim = getattr(ctx, "area_claim", None)
        if not claim:
            return Result(self.id, Status.SKIP, ("no area is claimed in this worktree",))
        path, text = co.locate(getattr(ctx, "trusted_read", ctx.read))
        if path is None:
            return Result(self.id, Status.SKIP, ("no CODEOWNERS file at the trusted base, so there are no areas",))
        rules, shared = co.parse(text), co.shared_areas(text)
        paths = co.touched_paths(getattr(ctx, "pr_file_changes", None), ctx.changed_files)
        areas = ((f, co.area_of(rules, f)) for f in paths)
        outside = [f"{f} -> {a}" for f, a in areas if a and a != claim and a not in shared]
        evidence = f"claimed area {claim}, {len(paths)} files"
        if outside:
            shown = ", ".join(outside[:20]) + (f" and {len(outside) - 20} more" if len(outside) > 20 else "")
            return Result(self.id, Status.FAIL, (
                f"{len(outside)} changed file(s) are outside the claimed area '{claim}': {shown}; hand that part to the "
                "owning area's agent in its own worktree and PR, or re-claim with "
                "`python3 -m botvaerk_checks areas claim <area>`",), evidence)
        return Result(self.id, Status.PASS, evidence=evidence)


CHECKS = [AreaClaim()]
