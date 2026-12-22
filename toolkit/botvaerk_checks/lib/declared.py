"""The areas an issue declares in its body: a line `Areas: ai, multi-tenant`. Grouping labels (`area:*`) are not read.

Names are the CODEOWNERS `# area: <name>` names plus the concern tags `ai` and `multi-tenant`. The line may be a
list item, a heading or bold; lines in HTML comments and code fences (an unfilled template) do not count.
"""
import re

HIDDEN = re.compile(r"<!--.*?(?:-->|$)|^[ \t]*(```|~~~).*?(?:^[ \t]*\1[^\n]*$|\Z)", re.S | re.M)
LINE = re.compile(r"^[ \t]*(?:(?:[-*+]|#+)[ \t]+)?[*_]*Areas[*_]*[ \t]*:(.*)$", re.I | re.M)


def name(value):
    """One area name, normalised; an old `area:` prefix in a configured value is dropped."""
    value = value.strip(" \t*_`.").lower()
    return value[5:].strip() if value.startswith("area:") else value


def areas(body):
    """The set of area names on the `Areas:` lines of an issue body."""
    found = {name(part) for line in LINE.findall(HIDDEN.sub("", body or "")) for part in line.split(",")}
    return found - {""}
