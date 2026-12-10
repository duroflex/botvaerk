"""Each test level maps to CI jobs that ran and are green (conclusion success; skipped or neutral does not count).

Param test_jobs = {"<level>": ["<job name>", ...]} (default empty, so the check skips).
"""
from ..api import Result, Status

GREEN = {"success"}  # skipped is not green: a skipped test job proved nothing


class TestJobsMap:
    __test__ = False  # not a pytest/unittest test class
    id = "build.test-jobs-map"
    stage = "build"
    owner = "qa"
    events = frozenset({"pr", "local"})
    requires = frozenset({"check_runs"})

    def run(self, ctx):
        jobs = ctx.config.params(self.id).get("test_jobs") or {}
        if not jobs:
            return Result(self.id, Status.SKIP, ("no test_jobs mapping configured for build.test-jobs-map",))
        by_name = {}
        for r in ctx.check_runs or []:
            ok = r.get("status") == "completed" and r.get("conclusion") in GREEN
            by_name[r.get("name")] = by_name.get(r.get("name"), True) and ok
        errs = []
        for level in sorted(jobs):
            for job in jobs[level]:
                if job not in by_name:
                    errs.append(f"test level '{level}': job '{job}' did not run; make CI run it")
                elif not by_name[job]:
                    errs.append(f"test level '{level}': job '{job}' is not green; fix it")
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs), f"{len(jobs)} levels")


CHECKS = [TestJobsMap()]
