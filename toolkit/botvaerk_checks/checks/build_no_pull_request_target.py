"""No workflow listens on pull_request_target (WARN, never blocks).

Since 2026-12-02 GitHub blocks pull_request_target by default in public repositories: every run ends in startup_failure
with no jobs, so a bot built on it silently never runs (miss 2026-12-10: stage bot, merge bot label, refresh guard).
It is also the classic way to run untrusted PR code with a write token. Use `pull_request` (read-only job, trusted-base
checkout), `workflow_run` or `push` instead.
https://github.blog/changelog/2026-11-02-pull_request_target-blocked-by-default-december-2
Param `allow` (default []): workflow file names that may use it (an Actions event policy allows them).
"""
import re

from ..api import Result, Status

# map form, list item, and the inline forms `on: pull_request_target` / `on: [push, pull_request_target]`
TRIGGER = re.compile(r"^\s*(?:-\s*)?pull_request_target\s*(?::|$)|^\s*['\"]?on['\"]?\s*:[^\n]*\bpull_request_target\b", re.M)
LINK = "https://github.blog/changelog/2026-11-02-pull_request_target-blocked-by-default-december-2"


def uncommented(text):
    return "\n".join(line.split(" #", 1)[0] if not line.lstrip().startswith("#") else "" for line in text.splitlines())


class NoPullRequestTarget:
    id = "build.no-pull-request-target"
    forge = "github"
    stage = "build"
    owner = "sre"
    events = frozenset({"pr", "local"})
    requires = frozenset({"tree"})

    def run(self, ctx):
        allow = set(ctx.config.params(self.id).get("allow") or [])
        files = [p for p in ctx.tree or [] if p.startswith(".github/workflows/") and p.endswith((".yml", ".yaml"))]
        if not files:
            return Result(self.id, Status.SKIP, ("no workflow files found",))
        hits = []
        for p in files:
            if p.rsplit("/", 1)[-1] in allow:
                continue
            text = ctx.read(p)
            if text and TRIGGER.search(uncommented(text)):
                hits.append(p)
        if hits:
            return Result(self.id, Status.WARN,
                          tuple(f"{p} uses pull_request_target, which GitHub blocks by default in public repos since "
                                f"2026-12-02 (runs end in startup_failure); use pull_request, workflow_run or push ({LINK})"
                                for p in hits), f"{len(files)} workflow files")
        return Result(self.id, Status.PASS, evidence=f"{len(files)} workflow files, none on pull_request_target")


CHECKS = [NoPullRequestTarget()]
