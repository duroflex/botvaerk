"""Runs in a throw-away interpreter (python -I, empty cwd, minimal env): loads one project check module,
contract-tests every check on an empty context, and writes {"findings": [...], "checks": [{"id", "owner"}]} to the
result file named by argv[2] (never to stdout; the parent discards stdout and stderr). No file, or any exit other
than 0, is treated as a FAIL by the parent."""
import json
import os
import sys
import types


def contract_findings(path, source, collected=None):
    from botvaerk_checks.api import Result, Status
    from botvaerk_checks.context.fixture import FixtureContext
    mod = types.ModuleType("botvaerk_project_doctor")
    try:
        exec(compile(source, path, "exec"), mod.__dict__)
    except BaseException as e:  # SystemExit at import must not pass as success
        return [f"Check module '{path}' cannot be loaded ({type(e).__name__}: {e}); fix the module."]
    found = list(getattr(mod, "CHECKS", []))
    if not found:
        return [f"Check module '{path}' exposes no CHECKS list; add CHECKS = [YourCheck()]."]
    findings = []
    for c in found:
        cid = getattr(c, "id", "?")
        if collected is not None:
            collected.append({"id": str(cid), "owner": str(getattr(c, "owner", None))})
        if not str(cid).startswith("project."):
            findings.append(f"Check id '{cid}' in '{path}' must start with 'project.'; rename it.")
            continue
        from botvaerk_checks import roles
        if getattr(c, "owner", None) not in roles.ROLE_IDS:
            findings.append(f"check {cid} has no owner role (owner is {getattr(c, 'owner', None)!r}); set owner to one of: {', '.join(sorted(roles.ROLE_IDS))}.")
            continue
        try:
            r = c.run(FixtureContext())
        except BaseException as e:
            findings.append(f"Check '{cid}' raised {type(e).__name__} on an empty context; it must return a Result instead.")
            continue
        if not isinstance(r, Result) or r.check_id != cid or not isinstance(r.status, Status):
            findings.append(f"Check '{cid}' must return a Result with its own id and a Status.")
        elif r.status is Status.SKIP and not any(f.strip() for f in r.findings):
            findings.append(f"Check '{cid}' returned SKIP without a reason; add one finding saying why.")
    return findings


def main():
    request = json.load(sys.stdin)
    sys.stdout = sys.stderr  # project prints go to the discarded stream
    collected = []
    findings = contract_findings(request["path"], request["source"], collected)
    with open(sys.argv[2], "x", encoding="utf-8") as f:  # exclusive: a result written earlier by anyone else is refused
        json.dump({"findings": findings, "checks": collected}, f)
    os._exit(0)
