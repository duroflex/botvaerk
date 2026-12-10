"""The PR's base branch is allowed for its head branch.

Param `allowed_bases`: ordered list of {"head": glob, "bases": [globs], "author": optional login}. The
first rule whose head glob matches (and whose author, if given, is the PR author) decides: the base must
match one of its bases. No matching rule = FAIL. Without the param every head may target only the default
branch (legacy param `default_branch`, default "main"). Hard rule, not configurable: a `claude/*` head is
never allowed onto a `claude/*` base (no stacked PRs). Config is read from the trusted root only. A leading `origin/` on the base
(local context) is stripped.
"""
from fnmatch import fnmatchcase

from ..api import Result, Status

AGENT = "claude/*"


def _legacy_fail(base, main):
    return (f"base is '{base}', not '{main}': do not stack PRs; wait for the parent PR to merge, "
            f"then branch from fresh {main} and retarget")


def _stacked(check_id, head, base):
    if fnmatchcase(head, AGENT) and fnmatchcase(base, AGENT):
        return Result(check_id, Status.FAIL,
                      (f"'{head}' targets '{base}': stacked PRs are not allowed (a {AGENT} branch never "
                       f"targets another {AGENT} branch); wait for the parent PR to merge, then branch "
                       f"from fresh main and retarget",),
                      f"head {head}, base {base}, rule hard-coded no stacking")
    return None


def evaluate(check_id, ctx, params, default_branch):
    if not ctx.pr:
        return Result(check_id, Status.SKIP, ("no pull request in context",))
    head = ctx.pr.get("head_ref", "")
    base = ctx.pr.get("base_ref", "")
    if base.startswith("origin/"):  # local context passes a remote-tracking ref (--base origin/main)
        base = base[len("origin/"):]
    author = ctx.pr.get("user", "")
    rules = params.get("allowed_bases")
    if rules is None:
        evidence = f"head {head}, base {base}, rule default (only {default_branch})"
        if base != default_branch:  # exact legacy message
            return Result(check_id, Status.FAIL, (_legacy_fail(base, default_branch),), evidence)
        return _stacked(check_id, head, base) or Result(check_id, Status.PASS, evidence=evidence)
    stacked = _stacked(check_id, head, base)
    if stacked:
        return stacked
    if not isinstance(rules, list) or not all(
            isinstance(r, dict) and isinstance(r.get("head"), str)
            and isinstance(r.get("bases"), list) and all(isinstance(b, str) for b in r["bases"])
            and isinstance(r.get("author", ""), str) for r in rules):
        return Result(check_id, Status.FAIL,
                      ('allowed_bases is malformed: expected a list of {"head": glob, "bases": [globs], '
                       '"author": optional login}',))
    for i, rule in enumerate(rules):
        if not fnmatchcase(head, rule["head"]):
            continue
        if rule.get("author") and rule["author"] != author:
            continue
        desc = f"#{i + 1} head {rule['head']} -> {', '.join(rule['bases'])}" + (
            f" (author {rule['author']})" if rule.get("author") else "")
        evidence = f"head {head}, base {base}, rule {desc}"
        if any(fnmatchcase(base, b) for b in rule["bases"]):
            return Result(check_id, Status.PASS, evidence=evidence)
        return Result(check_id, Status.FAIL,
                      (f"'{head}' may not target '{base}': allowed bases for this head are "
                       f"{', '.join(rule['bases'])} (rule {desc})",), evidence)
    return Result(check_id, Status.FAIL,
                  (f"no allowed_bases rule matches head '{head}' (author '{author}'): base '{base}' is not allowed",),
                  f"head {head}, base {base}, rule none")


def run_as(check_id, ctx):
    """Shared by build.base-allowed and its alias: same params, legacy default_branch from build.base-is-main."""
    params = ctx.config.params("build.base-allowed")
    legacy = ctx.config.params("build.base-is-main")
    main = params.get("default_branch", legacy.get("default_branch", "main"))
    return evaluate(check_id, ctx, params, main)


class BaseAllowed:
    id = "build.base-allowed"
    stage = "build"
    owner = "developer"
    events = frozenset({"pr", "local"})
    requires = frozenset({"pr"})

    def run(self, ctx):
        return run_as(self.id, ctx)


CHECKS = [BaseAllowed()]
