"""Runs in a throw-away interpreter (python -I, empty cwd, minimal env): loads one project check module,
contract-tests every check on an empty context, and prints ONE JSON line {"findings": [...]} on the real stdout.
No output, or any exit other than 0, is treated as a FAIL by the parent."""
import json
import os
import sys
import types


def contract_findings(path, source):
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
        if not str(cid).startswith("project."):
            findings.append(f"Check id '{cid}' in '{path}' must start with 'project.'; rename it.")
            continue
        from botvaerk_checks import roles
        if getattr(c, "owner", None) not in roles.ROLE_IDS:
            findings.append(f"Check '{cid}' has owner {getattr(c, 'owner', None)!r}; set owner to one of: {', '.join(sorted(roles.ROLE_IDS))}.")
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
    real_stdout = sys.stdout
    sys.stdout = sys.stderr  # project prints must not forge the result line
    findings = contract_findings(request["path"], request["source"])
    real_stdout.write(json.dumps({"findings": findings}) + "\n")
    real_stdout.flush()
    os._exit(0)
