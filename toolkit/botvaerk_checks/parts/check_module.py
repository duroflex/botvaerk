"""A project check module: loads, ids start with 'project.', every check honours the contract."""
import types

from ..api import Result, Status
from ..context.fixture import FixtureContext

KIND = "check-module"
FIELDS = ("path",)


def validate(part, root):
    path = part["path"]
    if not path.startswith(root.project_check_dir + "/") or not path.endswith(".py"):
        return [f"Check module '{path}' must be a .py file inside {root.project_check_dir}/."]
    source = root.read(path)
    if source is None:
        return [f"Check module '{path}' does not exist; create it or remove the part."]
    mod = types.ModuleType("botvaerk_project_doctor")
    try:
        exec(compile(source, path, "exec"), mod.__dict__)
    except Exception as e:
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
        try:
            r = c.run(FixtureContext())
        except Exception as e:
            findings.append(f"Check '{cid}' raised {type(e).__name__} on an empty context; it must return a Result instead.")
            continue
        if not isinstance(r, Result) or r.check_id != cid or not isinstance(r.status, Status):
            findings.append(f"Check '{cid}' must return a Result with its own id and a Status.")
        elif r.status is Status.SKIP and not any(f.strip() for f in r.findings):
            findings.append(f"Check '{cid}' returned SKIP without a reason; add one finding saying why.")
    return findings
