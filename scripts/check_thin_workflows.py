#!/usr/bin/env python3
"""A workflow only checks out, hands over values and calls a command: logic belongs in tested Python.

Fails a `run:` block of .github/workflows with more than MAX_LINES lines that are no comment, and one that runs `gh` or names
the API host, and a step that uses
actions/github-script, unless .botvaerk/thin-workflows-allowlist.json lists the step with a reason. A key of that JSON object is
"<file>: <job id>: <step name, or #<position>>". A listed step that no longer needs its line fails too, and so does a
workflow that cannot be read. Usage: python3 scripts/check_thin_workflows.py [repo root]
"""
import json
import os
import re
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "toolkit"))

from botvaerk_checks.lib import rules  # noqa: E402

WF_DIR = ".github/workflows"
ALLOWLIST = ".botvaerk/thin-workflows-allowlist.json"
MAX_LINES = 12
SCRIPT_ACTION = "actions/github-script@"
HOST_CALL = re.compile(r"(?<![\w.-])gh\s|api\.github|GITHUB_API_URL|github\.api_url")


def faults(step):
    """Why this step is not thin; [] when it is."""
    if str(step.get("uses", "")).lower().startswith(SCRIPT_ACTION):
        return ["holds a script in the workflow (actions/github-script)"]
    run = step.get("run", "")
    lines = [line for line in run.split("\n") if line.strip() and not line.strip().startswith("#")]
    out = [f"{len(lines)} lines of shell (at most {MAX_LINES})"] if len(lines) > MAX_LINES else []
    if any(HOST_CALL.search(line) for line in lines):
        out.append("calls the host directly")
    return out


def steps(name, text):
    """(key, step) of every step of a workflow; raises ValueError on anything that cannot be read."""
    jobs = rules.load_workflow(text).get("jobs")
    if not isinstance(jobs, dict):
        raise ValueError("no jobs mapping")
    for job_id, job in jobs.items():
        if not isinstance(job, dict) or not isinstance(job.get("steps", []), list):
            raise ValueError(f"job {job_id} cannot be read")
        for i, step in enumerate(job.get("steps", []), 1):
            if not isinstance(step, dict) or not isinstance(step.get("run", ""), str):
                raise ValueError(f"job {job_id}, step {i} cannot be read")
            yield f"{name}: {job_id}: {step.get('name') or f'#{i}'}", step


def problems(workflows, allowed):
    """Sentences, one per finding. workflows: {file name: text}; allowed: {key: reason}."""
    out, used = [], set()
    for name, text in sorted(workflows.items()):
        try:
            found = list(steps(name, text))
        except ValueError as e:   # WorkflowError is one
            out.append(f"{name}: cannot be read ({e})")
            continue
        for key, step in found:
            why = faults(step)
            if why and key in used:
                out.append(f"{key}: two steps share this name; give each its own")
            elif why and key not in allowed:
                out.append(f"{key}: {'; '.join(why)}. Move it into a command, or list the step in {ALLOWLIST} with a reason")
            if why:
                used.add(key)
    for key, reason in sorted(allowed.items()):
        if key not in used:
            out.append(f"{ALLOWLIST} lists {key}, which needs no line: remove it")
        elif not isinstance(reason, str) or not reason.strip():
            out.append(f"{ALLOWLIST} gives no reason for {key}")
    return out


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    root = args[0] if args else ROOT
    folder = os.path.join(root, WF_DIR)
    workflows = {}
    for name in sorted(os.listdir(folder)):
        if name.endswith((".yml", ".yaml")):
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                workflows[name] = f.read()
    path = os.path.join(root, ALLOWLIST)
    allowed = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            allowed = json.load(f)
    found = problems(workflows, allowed)
    for line in found:
        print(line)
    if not found:
        print(f"thin workflows ok: {len(workflows)} workflows, {len(allowed)} listed steps")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
