"""How much QA a diff needs, decided by script: low (no QA report), trivial (self-check), light (Haiku or Sonnet) or deep (Opus;
Sonnet if the builder was Opus)."""
from fnmatch import fnmatchcase

from ..checks.build_protected_path_pure import DEFAULT as PROTECTED
from ..checks.build_ready_means_ready import is_trivial
from . import low_risk
from .protected import is_protected, matches

RISKY = [".github/workflows/*", ".github/actions/*", "*token*", "*secret*", "*credential*", "*permission*",
         "plugins/*/hooks/*", "toolkit/*gate*", "toolkit/*check*", "scripts/*gate*", "scripts/*check*", "docs/adr/*", "*/security/*", "security/*", *PROTECTED]
DEEP_LINES = 400
# files that instruct agents (lowercase): never low, like anything in a dot folder (.claude, .github, .cursor, ...)
AGENT_FILES = ("claude.md", "claude.local.md", "agents.md", "agents.override.md", "gemini.md", "skill.md")
EVIDENCE = "tier={}; QA model should be: trivial=self-check, light=Haiku or Sonnet, deep=Opus (Sonnet if the builder was Opus)"


LOW_EVIDENCE = "tier=low; no QA report required: every changed file is a plain file on low_risk_paths, none risky or protected"


def path_problem(paths, low, params=None, entries=()):
    """None when these paths may be a low-risk change, else why not. The built-in risky globs and protected paths always
    count, also when params risky_globs replaces the default for the other tiers."""
    globs = [*RISKY, *((params or {}).get("risky_globs") or [])]
    if not low:
        return f"no {low_risk.KEY}"
    if not paths:
        return "no changed file"
    for f in paths:
        *folders, name = f.split("/")
        if name.lower() in AGENT_FILES or any(d.startswith(".") for d in folders):
            return f"{f!r} instructs agents (a dot folder or an agent file)"
        if any(fnmatchcase(f.lower(), g.lower()) for g in globs):
            return f"{f!r} is a risky path"
        if is_protected(f, entries):
            return f"{f!r} is a protected path"
        if not any(low_risk.matches(f, g) for g in low):
            return f"{f!r} is not on {low_risk.KEY}"
    return None


def for_context(ctx):
    """The tier of the context's pull request; validate.qa-tier and validate.qa-report share it."""
    params, entries = ctx.config.params("validate.qa-tier"), ctx.config.protected_paths
    low = ctx.config.low_risk_paths
    lines = (ctx.pr.get("additions") or 0) + (ctx.pr.get("deletions") or 0) if ctx.pr.get("additions") is not None else None
    return tier(ctx.changed_files, lines, params, entries, low, lambda: ctx.low_risk_problem(low, params, entries))


def tier(files, lines, params=None, entries=(), low=(), confirm=None):
    """'deep' if any file matches a risky glob (params risky_globs replaces the default) or lines > params deep_lines
    (400); else 'trivial' by build.ready-means-ready's is_trivial; else 'light'. Deep wins over trivial.
    `entries` are the project's protected paths: never trivial, and deep unless risky_globs is set.

    'low' (before all of these, whatever the size) when `low` (low_risk_paths) is set, path_problem finds nothing and
    `confirm()` (reads the change itself: complete, plain files only) returns None; without `confirm` never low. With `low`
    set, deep_lines 0 makes every other change deep, also one without counted lines (binary, pure rename)."""
    params = params or {}
    globs = params.get("risky_globs") or RISKY
    files = list(files or [])
    if low and confirm is not None and path_problem(files, low, params, entries) is None and confirm() is None:
        return "low"
    if (low and params.get("deep_lines") == 0) or any(fnmatchcase(f.lower(), g.lower()) for f in files for g in globs) or (lines or 0) > params.get("deep_lines", DEEP_LINES) or (
            not params.get("risky_globs") and any(matches(f, e) for f in files for e in entries)):
        return "deep"
    return "trivial" if is_trivial(files, lines, entries=entries) else "light"
