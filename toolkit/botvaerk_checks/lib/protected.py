"""The project's protected paths: ONE source, the top-level `protected_paths` of .botvaerk/config.json (#152).

The entries are always in addition to the built-ins (BUILTIN_GLOBS here, PROTECTED_PREFIXES in botvaerk_merge_bot.py). The merge
bot, the next bot, refresh-open-prs and the checks read them, always from a trusted copy (base commit or base/default branch),
never from the PR head, and all judge them with `matches`.
"""
from fnmatch import fnmatchcase

from .. import strict_json

KEY = "protected_paths"
CONFIG_PATH = ".botvaerk/config.json"
BUILTIN_GLOBS = (".github/workflows/*", ".github/actions/*", ".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS",
                 ".botvaerk/*", "toolkit/*")
PREFIX_ENDINGS = ("/", "_", "-")  # an entry ending like this is plainly a prefix: the same text as a glob covers nothing


def _dead(entry):
    """True when the entry can match no repo path: paths have no `//`, and no `.` or `..` directory. A last segment of dots
    stays, because `ops/.` is a prefix of `ops/.env`."""
    return "//" in entry or any(part in (".", "..") for part in entry.split("/")[:-1])


def parse(value):
    """The entries as a tuple, leading slashes stripped. ValueError for any other shape: a value that is not a list (also
    null; callers pass [] for a missing key), an entry that is not a string, is empty (it would be a prefix of every path)
    or can match no path (`./ops/`)."""
    if not isinstance(value, list) or not all(isinstance(e, str) and e.strip().lstrip("/") for e in value):
        raise ValueError(f"{KEY} must be a list of non-empty path prefixes or globs")
    entries = tuple(e.strip().lstrip("/") for e in value)
    dead = [e for e in entries if _dead(e)]
    if dead:
        raise ValueError(f"{KEY} entries can protect nothing, write them from the repo root without `./`, `../` or `//`: "
                         f"{', '.join(dead)}")
    return entries


def matches(path, entry):
    """One meaning for every reader: the entry is a path PREFIX (what the bot always did) OR a glob whose `*` also crosses `/`
    (what the checks always did). The union can only protect more than either, never less."""
    return path.startswith(entry) or fnmatchcase(path, entry)


def is_protected(path, entries=()):
    """Built-in globs, plus the project's entries."""
    return any(fnmatchcase(path, g) for g in BUILTIN_GLOBS) or any(matches(path, e) for e in entries)


def from_config_text(text):
    """The entries of a config.json text. None (no file) is empty; anything unreadable is a ValueError (fail closed)."""
    if text is None:
        return ()
    try:
        data = strict_json.loads(text)
        if not isinstance(data, dict):
            raise ValueError("the config must be a JSON object")
        return parse(data.get(KEY, []))
    except ValueError as e:
        raise ValueError(f"cannot read {KEY} from {CONFIG_PATH}: {e}") from None


def from_branches(forge, base):
    """The entries on the default branch and on the PR's base branch (one read when they are the same), never on the PR head.
    Both are read so that an integration branch can add entries but never drop one. A missing file is empty; a failed read or a
    malformed file raises, so the caller decides nothing."""
    out = []
    for ref in dict.fromkeys(r for r in (forge.default_branch(), base) if r):
        try:
            out += from_config_text(forge.file_text(CONFIG_PATH, ref))
        except ValueError as e:
            raise ValueError(f"{e} (branch {ref!r})") from None
    return tuple(dict.fromkeys(out))


def covered(entry, globs):
    """True when every path `entry` protects is matched by one of the override `globs` (conservative: may answer False)."""
    for g in globs:
        if g == entry and not entry.endswith(PREFIX_ENDINGS):
            return True
        head = g.rstrip("*")
        if g.endswith("*") and not any(c in head for c in "*?[") and entry.rstrip("*").startswith(head):
            return True
    return False
