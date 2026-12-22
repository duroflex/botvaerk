"""How much QA a diff needs, decided by script: trivial (self-check), light (Haiku or Sonnet) or deep (Opus; Sonnet if the builder was Opus)."""
from fnmatch import fnmatchcase

from ..checks.build_protected_path_pure import DEFAULT as PROTECTED
from ..checks.build_ready_means_ready import is_trivial
from .protected import matches

RISKY = [".github/workflows/*", ".github/actions/*", "*token*", "*secret*", "*credential*", "*permission*",
         "plugins/*/hooks/*", "toolkit/*gate*", "toolkit/*check*", "scripts/*gate*", "scripts/*check*", "docs/adr/*", "*/security/*", "security/*", *PROTECTED]
DEEP_LINES = 400
EVIDENCE = "tier={}; QA model should be: trivial=self-check, light=Haiku or Sonnet, deep=Opus (Sonnet if the builder was Opus)"


def tier(files, lines, params=None, entries=()):
    """'deep' if any file matches a risky glob (params risky_globs replaces the default) or lines > params deep_lines
    (400); else 'trivial' by build.ready-means-ready's is_trivial; else 'light'. Deep wins over trivial.
    `entries` are the project's protected paths: never trivial, and deep unless risky_globs is set."""
    params = params or {}
    globs = params.get("risky_globs") or RISKY
    files = list(files or [])
    if any(fnmatchcase(f.lower(), g.lower()) for f in files for g in globs) or (lines or 0) > params.get("deep_lines", DEEP_LINES) or (
            not params.get("risky_globs") and any(matches(f, e) for f in files for e in entries)):
        return "deep"
    return "trivial" if is_trivial(files, lines, entries=entries) else "light"
