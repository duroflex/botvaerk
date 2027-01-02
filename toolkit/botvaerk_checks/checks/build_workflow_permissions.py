"""A job that calls a reusable workflow grants it every permission its jobs declare.

Otherwise GitHub rejects the run at startup. Local callees are read from the PR head; a remote callee must be listed in
params callee_permissions: {"owner/repo/.github/workflows/x.yml": ["contents: read", "issues: write"]}. Unknown remote = WARN.
Simple line-based reading: top-level or job-level `permissions:` as a block, `{}`, `read-all` or `write-all`.
"""
import re

from ..api import Result, Status
from .build_actions_pinned import is_workflow, present_files

RANK = {"none": 0, "read": 1, "write": 2}


def _ind(line):
    return len(line) - len(line.lstrip())


def _lines(text):
    return [l.split(" #")[0].rstrip() for l in text.splitlines() if l.split(" #")[0].strip() and not l.lstrip().startswith("#")]


def _children(lines, i):
    out = []
    for l in lines[i + 1:]:
        if _ind(l) <= _ind(lines[i]):
            break
        out.append(l)
    return out


def _perms(lines, i):
    """Value of the `permissions:` key at lines[i]: dict scope->level, or 'read-all' / 'write-all'."""
    rest = lines[i].split(":", 1)[1].strip()
    if rest and rest != "{}":
        return rest
    out = {}
    for l in _children(lines, i):
        k, _, v = l.strip().partition(":")
        out[k.strip()] = v.strip()
    return out


def parse(text):
    """(top-level permissions or None, {job: {'uses': str or None, 'perms': value or None}})."""
    lines = _lines(text)
    top, jobs = None, {}
    for i, l in enumerate(lines):
        if _ind(l) == 0 and l.startswith("permissions:"):
            top = _perms(lines, i)
        if _ind(l) == 0 and l.startswith("jobs:"):
            body = _children(lines, i)
            if not body:
                continue
            jind = min(_ind(x) for x in body)
            for j, x in enumerate(body):
                if _ind(x) != jind or not x.strip().endswith(":"):
                    continue
                job = {"uses": None, "perms": None}
                jb = _children(body, j)
                kind = min((_ind(y) for y in jb), default=0)
                for k, y in enumerate(jb):
                    if _ind(y) != kind:
                        continue
                    if y.strip().startswith("uses:"):
                        job["uses"] = y.split(":", 1)[1].strip().strip("'\"")
                    elif y.strip().startswith("permissions:"):
                        job["perms"] = _perms(jb, k)
                jobs[x.strip()[:-1]] = job
    return top, jobs


def needed(text):
    """Permissions a workflow's jobs declare, merged to the highest level per scope; None when unreadable (write-all etc.)."""
    top, jobs = parse(text)
    out = {}
    for job in jobs.values():
        p = job["perms"] if job["perms"] is not None else top
        if isinstance(p, str):
            return None
        for scope, level in (p or {}).items():
            if RANK.get(level, 0) > RANK.get(out.get(scope), -1):
                out[scope] = level
    return out


def missing(granted, required):
    if granted == "write-all":
        return []
    out = []
    for scope, level in required.items():
        have = granted.get(scope, "none") if isinstance(granted, dict) else "read" if granted == "read-all" else "none"
        if RANK.get(level, 0) > RANK.get(have, 0) and level != "none":
            out.append(f"{scope}: {level}")
    return out


class WorkflowPermissions:
    id = "build.workflow-permissions"
    forge = "github"
    stage = "build"
    owner = "sre"
    events = frozenset({"pr", "local"})
    requires = frozenset({"changed_files"})

    def run(self, ctx):
        files = [p for p in present_files(ctx) if is_workflow(p) and p.startswith(".github/workflows/")]
        if not files:
            return Result(self.id, Status.SKIP, ("no workflow files changed",))
        remote_known = ctx.config.params(self.id).get("callee_permissions") or {}
        errs, warns, calls = [], [], 0
        for path in files:
            text = ctx.read(path)
            if text is None:
                errs.append(f"{path} changed but cannot be read; make it readable so its permissions can be checked")
                continue
            top, jobs = parse(text)
            for name, job in jobs.items():
                uses = job["uses"]
                if not uses:
                    continue
                calls += 1
                granted = job["perms"] if job["perms"] is not None else top
                granted = {} if granted is None else granted
                where = f"{path} job '{name}' calls {uses}"
                if uses.startswith("./"):
                    callee = ctx.read(uses[2:])
                    required = needed(callee) if callee is not None else None
                    if required is None:
                        warns.append(f"{where}; its permissions cannot be read, check them by hand")
                        continue
                else:
                    key = uses.split("@")[0]
                    listed = remote_known.get(key)
                    if listed is None:
                        warns.append(f"{where}; add '{key}' to params callee_permissions in .botvaerk/config.json to check it")
                        continue
                    required = dict(s.replace(" ", "").split(":", 1) for s in listed)
                lacks = missing(granted, required)
                if lacks:
                    errs.append(f"{where} but its 'permissions:' lack {', '.join(lacks)}; add them to the caller job")
        if not calls and not errs:
            return Result(self.id, Status.SKIP, ("no job calls a reusable workflow",))
        status = Status.FAIL if errs else Status.WARN if warns else Status.PASS
        return Result(self.id, status, tuple(errs + warns), f"{calls} reusable calls")


CHECKS = [WorkflowPermissions()]
