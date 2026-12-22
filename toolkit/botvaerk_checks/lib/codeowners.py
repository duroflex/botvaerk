"""GitHub-style CODEOWNERS matching: last match wins, areas from `# area: <name>` headers.

Pattern rules (gitignore flavoured, as GitHub applies them):
- a leading `/`, or a `/` anywhere inside the pattern, anchors it to the repo root; otherwise it matches at any depth;
- a trailing `/` matches a directory and everything under it;
- `*` and `?` never cross `/`; `**` does (`**/x`, `x/**`, `a/**/b`);
- a pattern whose last segment has no wildcard also owns everything below it (`docs`, `/docs`);
- no character classes or negation (GitHub does not support them in CODEOWNERS), a `\\` escapes the next char.
Also used for `.gitattributes` patterns, which follow the same shape.
"""
import re
from collections import namedtuple

LOCATIONS = (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS")  # GitHub's lookup order
Rule = namedtuple("Rule", "pattern owners area regex")
_AREA = re.compile(r"^#\s*area:\s*(.*?)\s*$", re.IGNORECASE)
_cache = {}


def pattern_regex(pattern):
    if pattern in _cache:
        return _cache[pattern]
    dir_only = pattern.endswith("/")
    core = pattern.strip("/")
    anchored = pattern.startswith("/") or "/" in core
    out, i = [], 0
    while i < len(core):
        c = core[i]
        if core.startswith("**", i):
            i += 2
            if core.startswith("/", i) and (i == 2 or core[i - 3] == "/"):  # `**/` -> zero or more directories
                out.append("(?:.*/)?")
                i += 1
            else:
                out.append(".*")
            continue
        if c == "\\" and i + 1 < len(core):
            out.append(re.escape(core[i + 1]))
            i += 2
            continue
        out.append("[^/]*" if c == "*" else "[^/]" if c == "?" else re.escape(c))
        i += 1
    last = core.rsplit("/", 1)[-1]
    below = "/.*" if dir_only else ("(?:/.*)?" if not re.search(r"[*?]", last) else "")
    rx = re.compile(("" if anchored else "(?:.*/)?") + "".join(out) + below, re.DOTALL)
    _cache[pattern] = rx
    return rx


def matches(pattern, path):
    return pattern_regex(pattern).fullmatch(path.lstrip("/")) is not None


def parse(text):
    """Rules in file order. A rule carries the area of the closest `# area: <name>` header above it (None before any)."""
    rules, area = [], None
    for raw in (text or "").splitlines():
        line = raw.strip()
        m = _AREA.match(line)
        if m:
            area = m.group(1) or None
            continue
        tokens = line.split("#", 1)[0].split() if not line.startswith("#") else []
        if tokens:
            rules.append(Rule(tokens[0], tuple(tokens[1:]), area, pattern_regex(tokens[0])))
    return rules


def locate(read):
    """(path, text) of the first CODEOWNERS file `read(path)` finds, or (None, None)."""
    for p in LOCATIONS:
        text = read(p)
        if text is not None:
            return p, text
    return None, None


def owning_rule(rules, path):
    """The last rule matching `path`, or None. A rule without owners matches but un-owns the file, so it counts as None."""
    hit = None
    for r in rules:
        if r.regex.fullmatch(path.lstrip("/")):
            hit = r
    return hit if hit and hit.owners else None


def touched_paths(pr_file_changes, changed_files):
    """Paths the PR adds or changes: no deletions, no old names of renames. Falls back to changed_files."""
    if pr_file_changes:
        return sorted({f["filename"] for f in pr_file_changes if f.get("status") != "removed"})
    return sorted(set(changed_files or []))


def unowned(rules, paths):
    return [p for p in paths if owning_rule(rules, p) is None]
