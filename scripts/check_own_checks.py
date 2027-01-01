#!/usr/bin/env python3
"""Every engine check runs in one of Botvaerk's own workflows, or is listed under `does_not_fit` in .botvaerk/config.json.

A check runs when `rules.wired_workflows` counts it (the reusable toolkit workflow, or the strict one-line command) or when a
step of our own workflows names its id with `--only`. Our own workflows are the files that are not `reusable-*.yml`, plus the
reusable ones they call by local path: a reusable workflow that nothing here calls runs nothing here.
Fails naming every check that neither runs nor is listed, every listed id that is no check, and every listed id that a
workflow runs with `--only`. Usage: python3 scripts/check_own_checks.py [repo root]
"""
import json
import os
import re
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "toolkit"))

from botvaerk_checks import runner  # noqa: E402
from botvaerk_checks.lib import rules  # noqa: E402

REPO = "duroflex/botvaerk"
WF_DIR = ".github/workflows"
ONLY = re.compile(r"--only[ =]+([A-Za-z0-9_.,-]+)")


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def own_workflows(workflows):
    """{path: text} of the workflows that run here. `workflows`: {file name: text} of the whole folder."""
    todo = [n for n in workflows if not n.startswith("reusable-")]
    seen = set()
    while todo:
        name = todo.pop()
        if name in seen or name not in workflows:
            continue
        seen.add(name)
        todo += re.findall(r"(?m)^\s+uses:\s*\./\.github/workflows/([\w.-]+)", workflows[name])
    return {f"{WF_DIR}/{n}": workflows[n] for n in sorted(seen)}


def named_with_only(workflows):
    """Check ids that a `run:` step names with `--only` (not in a job or step with continue-on-error)."""
    ids = set()
    for text in workflows.values():
        for job in rules.load_workflow(text)["jobs"].values():
            if "continue-on-error" in job:
                continue
            for step in job.get("steps") or []:
                if "continue-on-error" in step:
                    continue
                for line in str(step.get("run", "")).split("\n"):
                    if not line.lstrip().startswith("#"):
                        for found in ONLY.findall(line):
                            ids |= set(filter(None, found.split(",")))
    return ids


def problems(checks, does_not_fit, workflows):
    """Sentences, one per finding. checks: the discovered checks; workflows: {file name: text}."""
    own = own_workflows(workflows)
    only = named_with_only(own)
    ids = {c.id for c in checks}
    out = [f"{c.id} runs in no workflow here and is not under does_not_fit in .botvaerk/config.json"
           for c in checks
           if c.id not in does_not_fit and c.id not in only and not rules.wired_workflows(c.id, c, own, REPO)]
    out += [f"does_not_fit lists {i}, which is no check" for i in sorted(set(does_not_fit) - ids)]
    out += [f"does_not_fit lists {i}, but a workflow runs it with --only" for i in sorted(set(does_not_fit) & only)]
    return out


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    root = args[0] if args else ROOT
    folder = os.path.join(root, WF_DIR)
    workflows = {n: _read(os.path.join(folder, n)) for n in sorted(os.listdir(folder)) if n.endswith((".yml", ".yaml"))}
    does_not_fit = json.loads(_read(os.path.join(root, ".botvaerk", "config.json"))).get("does_not_fit", {})
    checks = runner.discover(os.path.join(root, ".botvaerk", "checks"), root)
    found = problems(checks, does_not_fit, workflows)
    for line in found:
        print(line)
    if not found:
        print(f"own checks ok: {len(checks)} checks, {len(does_not_fit)} do not fit, all others run")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
