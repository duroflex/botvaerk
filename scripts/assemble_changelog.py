#!/usr/bin/env python3
"""Assemble changelog fragments into a new CHANGELOG.md version section (release step).

Usage: python3 scripts/assemble_changelog.py [<version>] [--bump major|minor|patch] [--since REF] [--force]
                                             [fragments_dir] [changelog]
Reads every changelog.d/*.md except README.md in filename order, writes '## <version>' above the
newest existing version heading of CHANGELOG.md, then deletes the fragments.
Both plugins, toolkit/VERSION and marketplace.json next to the changelog get the same number.

The number, from the newest CHANGELOG version: a first new number when a fragment's bullet starts with **Breaking** or the public surface
(scripts/public_surface.py) lost something since the last release; else a second one when the surface gained something;
else a third one. Before 1.0.0 breaking gives a new second number and anything else a new third one; 1.0.0 is only ever
asked for by name. The last release is the commit that added its CHANGELOG heading (--since: another ref); when its
surface cannot be read, give a version or --bump. A version or --bump below what is computed needs --force.
Exit 0 = done, 1 = bad input (no fragments, bad or duplicate version).
"""
import argparse
import os
import re
import sys

import check_versions
import public_surface

VERSION = re.compile(r"^\d+\.\d+\.\d+$")
LEVELS = ("patch", "minor", "major")


def fragment_files(directory):
    return sorted(n for n in os.listdir(directory) if n.endswith(".md") and n != "README.md")


def bullets(text):
    text = text.strip()
    return text if text.startswith("- ") else "- " + text


def assemble(changelog_text, version, fragments):
    section = f"## {version}\n" + "\n".join(bullets(f) for f in fragments) + "\n\n"
    lines = changelog_text.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if line.startswith("## "):
            return "".join(lines[:i]) + section + "".join(lines[i:])
    return changelog_text.rstrip("\n") + "\n\n" + section.rstrip("\n") + "\n"


def parts(version):
    return tuple(int(x) for x in version.split("."))


def next_version(last, level):
    major, minor, patch = parts(last)
    if major == 0:   # semver lets anything change before 1.0.0: every step is one place lower
        level = "minor" if level == "major" else "patch"
    if level == "major":
        return f"{major + 1}.0.0"
    return f"{major}.{minor + 1}.0" if level == "minor" else f"{major}.{minor}.{patch + 1}"


def surface_level(root, last, since):
    """What the surface says since the last release: a level, or None when it cannot be told."""
    try:
        if not since:
            heading = rf"^## v?{last.replace('.', '[.]')}[[:space:]]*$"
            since = public_surface.git(root, "log", "--format=%H", "-G", heading, "--", "CHANGELOG.md").split()[-1]
        broken, added = public_surface.compare(public_surface.at(root, since), public_surface.collect(public_surface.Tree(root)))
    except (OSError, ValueError, SyntaxError, IndexError) as e:
        print(f"note: the surface of the last release cannot be read ({str(e)[:120] or 'no such commit'})")
        return None
    for line in broken:
        print(f"broken since the last release: {line}")
    return "major" if broken else "minor" if added else "patch"


def pick_version(args, root, text, contents):
    """The version to write; raises ValueError."""
    last = check_versions.newest_version(text) or "0.0.0"
    level = surface_level(root, last, args.since)
    if level is None and not (args.version or args.bump):
        raise ValueError("give a version or --bump: the public surface of the last release is unknown")
    if any(public_surface.breaking_lines(c) for c in contents):
        level = "major"
    computed = next_version(last, level or "patch")
    asked = args.version or (args.bump and next_version(last, args.bump))
    if asked and parts(asked) < parts(computed) and not args.force:
        raise ValueError(f"{asked} is lower than {computed}, which these changes ask for; pass --force to use it anyway")
    return asked or computed


def main(argv):
    p = argparse.ArgumentParser(prog="assemble_changelog.py")
    p.add_argument("paths", nargs="*", metavar="version fragments_dir changelog")
    p.add_argument("--bump", choices=LEVELS)
    p.add_argument("--since", help="the last release, when its CHANGELOG commit is not the right one")
    p.add_argument("--force", action="store_true")
    args = p.parse_args(argv[1:])
    rest = list(args.paths)
    args.version = rest.pop(0) if rest and VERSION.match(rest[0]) else None
    directory = rest[0] if rest else "changelog.d"
    changelog = rest[1] if len(rest) > 1 else "CHANGELOG.md"
    if not os.path.isdir(directory):
        print("usage: assemble_changelog.py [<major.minor.patch>] [fragments_dir] [changelog]")
        return 1
    names = fragment_files(directory)
    if not names:
        print("no fragments to assemble")
        return 1
    with open(changelog, encoding="utf-8") as f:
        text = f.read()
    contents = []
    for n in names:
        with open(os.path.join(directory, n), encoding="utf-8") as f:
            body = f.read().strip()
        if not body:
            print(f"empty fragment {n}")
            return 1
        contents.append(body)
    if args.version and re.search(rf"^##\s+v?{re.escape(args.version)}\s*$", text, re.M):
        print(f"version {args.version} already in {changelog}")
        return 1
    root = os.path.dirname(os.path.abspath(changelog))
    try:
        version = pick_version(args, root, text, contents)
    except ValueError as e:
        print(e)
        return 1
    with open(changelog, "w", encoding="utf-8") as f:
        f.write(assemble(text, version, contents))
    check_versions.write_versions(root, version)
    for n in names:
        os.remove(os.path.join(directory, n))
    print(f"assembled {len(names)} fragments into {version}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
