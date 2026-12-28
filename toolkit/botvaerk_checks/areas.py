"""The `areas` tool: list the CODEOWNERS areas, look up paths, measure how well the areas fit history, claim one.

It reads CODEOWNERS from the working tree, so a draft map can be tried before it is committed. The claim is one line
in the file `botvaerk-area` in the git dir of the worktree, so every worktree has its own.
"""
import json
import os
import subprocess
import sys
from collections import Counter

from .lib import codeowners as co

CLAIM_FILE = "botvaerk-area"


def _git(cwd, *args):
    p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if p.returncode != 0:
        raise ValueError(f"git {' '.join(args)} failed: {p.stderr.strip()}")
    return p.stdout


def _claim_path(cwd):
    return os.path.join(cwd, _git(cwd, "rev-parse", "--git-dir").strip(), CLAIM_FILE)


def read_claim(cwd="."):
    """The area claimed in this worktree, or None."""
    try:
        with open(_claim_path(cwd), encoding="utf-8") as f:
            return f.readline().strip() or None
    except (OSError, ValueError):
        return None


class AreaMap:
    """Rules, shared areas and tracked files of the working tree."""

    def __init__(self, cwd="."):
        self.cwd = cwd
        self.top = _git(cwd, "rev-parse", "--show-toplevel").strip()
        path, text = co.locate(self._read)
        if path is None:
            raise ValueError(f"no CODEOWNERS file found (looked in {', '.join(co.LOCATIONS)})")
        self.rules = co.parse(text)
        self.shared = co.shared_areas(text)

    def _read(self, path):
        try:
            with open(os.path.join(self.top, path), encoding="utf-8") as f:
                return f.read()
        except FileNotFoundError:
            return None

    def area(self, path):
        return co.area_of(self.rules, path)

    def tracked(self):
        return [p for p in _git(self.top, "ls-files", "-z").split("\0") if p]

    def areas(self):
        """{area: [patterns]} of the rules that own something, in file order."""
        out = {}
        for r in self.rules:
            if r.owners:
                out.setdefault(r.area or r.pattern, []).append(r.pattern)
        return out

    def relative(self, path):
        """`path`, given relative to cwd, as a path from the repository root."""
        rel = os.path.relpath(os.path.join(os.path.realpath(self.cwd), path), os.path.realpath(self.top))
        if rel == ".." or rel.startswith(".." + os.sep):
            raise ValueError(f"'{path}' is outside the repository")
        return rel.replace(os.sep, "/")


def list_areas(m):
    files = Counter(m.area(p) for p in m.tracked())
    for name, patterns in m.areas().items():
        print(f"{name}{' (shared)' if name in m.shared else ''}: {files[name]} files, {' '.join(patterns)}")
    return 0


def of(m, paths):
    for path in paths:
        area = m.area(m.relative(path))
        print(" ".join([path, area or "unowned", *(["shared"] if area in m.shared else [])]))
    return 0


def measure(m, last, ref):
    """Judge the last `last` first-parent changes of `ref` against the areas; a change with no owned file is left out."""
    if ref.startswith("-"):
        raise ValueError(f"'{ref}' is not a ref: it starts with '-'")
    one = shared_only = crossing = left_out = 0
    combos, strays = Counter(), Counter()
    for line in _git(m.top, "log", "--first-parent", f"-{last}", "--format=%H %P", ref, "--").splitlines():
        sha, *parents = line.split()
        if not parents:
            continue
        diff = _git(m.top, "diff", "--name-only", "-z", "--no-renames", "--diff-filter=d", f"{sha}^", sha)
        owned = {p: m.area(p) for p in diff.split("\0") if p}
        owned = {p: a for p, a in owned.items() if a}
        files = Counter(a for a in owned.values() if a not in m.shared)
        if not owned:
            left_out += 1
        elif not files:
            shared_only += 1
        elif len(files) == 1:
            one += 1
        else:
            crossing += 1
            combos[" + ".join(sorted(files))] += 1
            majority = min(files, key=lambda a: (-files[a], a))
            strays.update(p for p, a in owned.items() if a != majority and a not in m.shared)
    counted = one + shared_only + crossing
    top = lambda c, n: sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[:n]
    return {"ref": ref, "changes": counted, "left_out": left_out, "one_area": one,
            "one_area_percent": round(100 * one / counted, 1) if counted else None,
            "shared_only": shared_only, "crossing": crossing,
            "fit_percent": round(100 * (one + shared_only) / counted, 1) if counted else None,
            "crossing_areas": top(combos, 10), "crossing_files": top(strays, 15),
            "unowned_files": sum(1 for p in m.tracked() if not m.area(p))}


def _markdown(r):
    pct = lambda v: "n/a" if v is None else f"{v}%"
    lines = [f"## Area fit on {r['ref']}", "",
             f"- changes counted: {r['changes']} (left out, no owned file: {r['left_out']})",
             f"- in one area: {r['one_area']} ({pct(r['one_area_percent'])})",
             f"- shared areas only: {r['shared_only']}",
             f"- crossing areas: {r['crossing']}",
             f"- fit (one area or shared only): {pct(r['fit_percent'])}",
             f"- tracked files without an owner: {r['unowned_files']}"]
    for title, key in (("Top crossing areas", "crossing_areas"), ("Top crossing files", "crossing_files")):
        if r[key]:
            lines += ["", f"### {title}", "", *(f"- {n}: {name}" for name, n in r[key])]
    return "\n".join(lines)


def fit(m, last, ref, minimum=None, fmt="md"):
    r = measure(m, last, ref)
    print(json.dumps(r, indent=2) if fmt == "json" else _markdown(r))
    low = minimum is not None and (not r["changes"] or 100 * (r["one_area"] + r["shared_only"]) / r["changes"] < minimum)
    return 1 if low else 0


def claim(area=None, clear=False, cwd="."):
    path = _claim_path(cwd)
    if clear:
        if os.path.exists(path):
            os.remove(path)
        print("area claim cleared")
    elif area is None:
        print(read_claim(cwd) or "no area claimed")
    else:
        m = AreaMap(cwd)
        if area in m.shared:
            raise ValueError(f"'{area}' is a shared area, which any agent may change; claim an area of your own")
        if area not in m.areas():
            raise ValueError(f"unknown area '{area}'; areas: {', '.join(a for a in m.areas() if a not in m.shared) or '(none)'}")
        with open(path, "w", encoding="utf-8") as f:
            f.write(area + "\n")
        print(f"claimed area {area}")
    return 0


def add_arguments(parser):
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("list", help="each area with its patterns and number of tracked files")
    actions.add_parser("of", help="the area of each path").add_argument("paths", nargs="+", metavar="PATH")
    f = actions.add_parser("fit", help="how many past changes stay in one area")
    f.add_argument("--last", type=int, default=150)
    f.add_argument("--ref", default="origin/main")
    f.add_argument("--min", type=float, help="exit 1 when the fit percent is lower")
    f.add_argument("--format", choices=["md", "json"], default="md")
    c = actions.add_parser("claim", help="show, set or clear the area of this worktree")
    what = c.add_mutually_exclusive_group()
    what.add_argument("area", nargs="?")
    what.add_argument("--clear", action="store_true")


def main(a):
    try:
        if a.action == "claim":
            return claim(a.area, a.clear)
        m = AreaMap()
        if a.action == "list":
            return list_areas(m)
        if a.action == "of":
            return of(m, a.paths)
        return fit(m, a.last, a.ref, a.min, a.format)
    except (OSError, ValueError) as ex:
        print(f"error: {ex}", file=sys.stderr)
        return 2
