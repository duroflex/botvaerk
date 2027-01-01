#!/usr/bin/env python3
"""Fail if a plugin folder holds scripts, hooks, shebang files, build files or command code blocks.

Usage: python3 scripts/check_plugin_dir.py [plugin_dir ...]
Default: plugins/botvaerk (relative to the repo root).
Exit 0 = clean, 1 = findings (one ::error:: line each).
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "toolkit"))
from botvaerk_forge import ci  # noqa: E402

SCRIPT_EXT = {".sh", ".bash", ".zsh", ".py", ".js", ".mjs", ".cjs", ".ts", ".rb", ".pl", ".ps1", ".bat", ".cmd"}
BUILD_NAMES = {
    "makefile", "dockerfile", "package.json", "package-lock.json", "pyproject.toml", "setup.py",
    "requirements.txt", "build.gradle", "pom.xml", "cargo.toml", "justfile", "taskfile.yml",
    "chart.yaml", "hooks.json",
}
SHELL_LANGS = {"sh", "bash", "shell", "zsh", "console", "terminal", "powershell", "ps1", "cmd", "bat"}
COMMAND_START = re.compile(
    r"^\s*(\$ |# ?)?(git|gh|kubectl|helm|docker|curl|wget|npm|npx|pip3?|python3?|bash|sh|sudo|make|argocd|cd|rm|mkdir|chmod)\s"
)
FENCE = re.compile(r"^\s*(`{3,}|~{3,})\s*([A-Za-z0-9_+-]*)")


def check_file(path, rel, out):
    base = os.path.basename(path).lower()
    ext = os.path.splitext(base)[1]
    if ext in SCRIPT_EXT:
        out.append(f"{rel}: script file ({ext})")
    if base in BUILD_NAMES:
        out.append(f"{rel}: build or hook file ({base})")
    if os.access(path, os.X_OK):
        out.append(f"{rel}: executable bit set")
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as e:
        out.append(f"{rel}: unreadable ({e})")
        return
    if raw.startswith(b"#!"):
        out.append(f"{rel}: shebang line")
    if ext not in (".md", ".txt"):
        return
    in_block, lang, fence = False, "", ""
    for n, line in enumerate(raw.decode("utf-8", "replace").splitlines(), 1):
        m = FENCE.match(line)
        if m and not in_block:
            in_block, fence, lang = True, m.group(1)[0], m.group(2).lower()
            if lang in SHELL_LANGS:
                out.append(f"{rel}:{n}: fenced {lang} code block")
        elif m and in_block and m.group(1)[0] == fence and not m.group(2):
            in_block = False
        elif in_block and lang in ("", "text") and COMMAND_START.match(line):
            out.append(f"{rel}:{n}: command line in a fenced block: {line.strip()[:60]}")


def main(argv):
    dirs = argv[1:] or ["plugins/botvaerk"]
    out = []
    for d in dirs:
        if not os.path.isdir(d):
            out.append(f"{d}: not a directory")
            continue
        for root, subdirs, files in os.walk(d):
            if "hooks" in subdirs:
                out.append(f"{os.path.relpath(os.path.join(root, 'hooks'))}: hooks folder")
            for name in files:
                p = os.path.join(root, name)
                check_file(p, os.path.relpath(p), out)
    for line in out:
        ci.error(line, title="plugin directory")
    if not out:
        print("ok: " + ", ".join(dirs) + " is clean")
    return 1 if out else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
