"""A change that matches the profile's operator-step triggers lists the operator steps in the PR body.

The profile section (param profile_section, default "Operator steps") lists path globs as bullets.
The PR body then needs an 'Operator steps' heading with content (say 'none' if no step is needed).
"""
import fnmatch
import re

from ..api import Result, Status


class OperatorSteps:
    id = "build.operator-steps"
    stage = "build"
    owner = "sre"
    events = frozenset({"pr", "local"})
    requires = frozenset({"pr", "changed_files", "profile"})

    def run(self, ctx):
        section = ctx.config.params(self.id).get("profile_section", "Operator steps")
        globs = [g.strip("` ") for g in ctx.profile.bullets(section)]
        if not globs:
            return Result(self.id, Status.SKIP, (f"profile has no '{section}' section with path globs",))
        hit = sorted(f for f in ctx.changed_files if any(fnmatch.fnmatch(f, g) for g in globs))
        if not hit:
            return Result(self.id, Status.SKIP, ("no changed file matches an operator-step trigger",))
        body = (ctx.pr or {}).get("body") or ""
        m = re.search(r"^#{1,6}\s*Operator steps\s*#*\s*$(.*?)(?=^#{1,6}\s|\Z)", body, re.I | re.M | re.S)
        ev = f"matched: {', '.join(hit)}"
        if m and m.group(1).strip():
            return Result(self.id, Status.PASS, evidence=ev)
        return Result(self.id, Status.FAIL, ("add an 'Operator steps' heading to the PR description with the steps in order (command, shell, expected output), or say none are needed",), ev)


CHECKS = [OperatorSteps()]
