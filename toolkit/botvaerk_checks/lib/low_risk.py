"""The project's low-risk paths: the top-level `low_risk_paths` of .botvaerk/config.json (#512).

Each entry is a glob from the repo root, matched folder by folder: `*`, `?` and `[...]` never cross `/` (so `docs/*.md` is
only the files directly in docs/), and a `**` folder stands for any number of folders. There is no prefix meaning: an exact
path matches only itself. Narrower than `protected_paths` on purpose, because a match here asks for less.
"""
from fnmatch import fnmatchcase

KEY = "low_risk_paths"


def parse(value):
    """The entries as a tuple. ValueError for anything else than a list of globs that can match a repo path."""
    if not isinstance(value, list) or not all(isinstance(e, str) and e for e in value):
        raise ValueError(f"{KEY} must be a list of non-empty globs")
    bad = [e for e in value if e != e.strip() or any(s in ("", ".", "..") or ("**" in s and s != "**") for s in e.split("/"))]
    if bad:
        raise ValueError(f"{KEY}: write globs from the repo root without a leading or trailing `/`, `./`, `../` or `//`, and "
                         f"`**` only as a whole folder (`docs/**/*.md`): {', '.join(map(repr, bad))}")
    return tuple(value)


def matches(path, glob):
    def walk(names, parts):
        if not parts:
            return not names
        if parts[0] == "**":
            if len(parts) == 1:
                return bool(names)
            return any(walk(names[i:], parts[1:]) for i in range(len(names) + 1))
        return bool(names) and fnmatchcase(names[0], parts[0]) and walk(names[1:], parts[1:])
    return walk(path.split("/"), glob.split("/"))
