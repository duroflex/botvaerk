"""Heading and section parsing shared by the PR description checks (build.pr-evidence, build.pr-replaces)."""
import re

HEADING = re.compile(r"^\s*#{1,6}\s")
FENCE_MARK = ("```", "~~~")
# Fences count only at the start of a line (leading spaces allowed); an inline ``` is ordinary text.
_NOISE = re.compile(r"^[ \t]*```.*?(?:^[ \t]*```|\Z)|^[ \t]*~~~.*?(?:^[ \t]*~~~|\Z)|<!--.*?(?:-->|\Z)", re.S | re.M)


def section_after(lines, i):
    """Lines after lines[i] up to the next heading of any level."""
    out = []
    for l in lines[i + 1:]:
        if HEADING.match(l):
            break
        out.append(l)
    return out


def real_lines(lines):
    """Non-empty lines that are not a code fence marker."""
    return [l for l in lines if l.strip() and not l.strip().startswith(FENCE_MARK)]


def strip_noise(body):
    """The text without fenced code blocks and HTML comments (an unclosed one runs to the end)."""
    return _NOISE.sub("", body or "")
