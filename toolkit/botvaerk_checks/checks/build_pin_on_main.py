"""A pinned reusable workflow or action of a sibling repo must point at a commit that is on that repo's main.

A SHA from a PR branch dies when the PR is squash-merged. Checks `uses: owner/repo/...@<40-hex>` in changed workflow files.
Params: repos (list of 'owner/repo'; default: other repos of the PR's owner), branch (default main).
An unknown answer (no API, no access) is a WARN, never a FAIL.
"""
import re

from ..api import Result, Status
from .build_actions_pinned import USES, is_workflow, present_files

PIN = re.compile(r"^([\w.-]+/[\w.-]+)(?:/[^@\s]*)?@([0-9a-f]{40})$")


class PinOnMain:
    id = "build.pin-on-main"
    forge = "github"
    stage = "build"
    owner = "sre"
    events = frozenset({"pr", "local"})
    requires = frozenset({"changed_files", "reachable_from"})

    def run(self, ctx):
        files = [p for p in present_files(ctx) if is_workflow(p)]
        if not files:
            return Result(self.id, Status.SKIP, ("no workflow files changed",))
        params = ctx.config.params(self.id)
        own = getattr(ctx, "repo", "") or ""
        repos = params.get("repos") or [own.split("/")[0] + "/*"]
        branch = params.get("branch", "main")
        bad, unknown, n = [], [], 0
        for path in files:
            for num, line in enumerate((ctx.read(path) or "").splitlines(), 1):
                m = USES.match(line)
                m = PIN.match(m.group(1)) if m else None
                if not m or not self._in_scope(m.group(1), repos, own):
                    continue
                n += 1
                ok = ctx.reachable_from(m.group(1), branch, m.group(2))
                where = f"{path}:{num} pins {m.group(1)}@{m.group(2)[:12]}"
                if ok is False:
                    bad.append(f"{where}, which is not on {branch}; pin a commit that is already merged to {branch}")
                elif ok is None:
                    unknown.append(f"{where}; cannot tell whether it is on {branch}")
        status = Status.FAIL if bad else Status.WARN if unknown else Status.PASS
        return Result(self.id, status, tuple(bad + unknown), f"{n} cross-repo pins")

    @staticmethod
    def _in_scope(repo, repos, own):
        if repo == own:
            return False
        return any(repo == r or (r.endswith("/*") and repo.startswith(r[:-1])) for r in repos)


CHECKS = [PinOnMain()]
