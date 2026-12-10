"""A project check module: loads, ids start with 'project.', every check honours the contract.
The module runs in a separate interpreter (no token, empty directory, 30 s limit) so it cannot end doctor early."""
import json
import os
import subprocess
import sys
import tempfile

from . import Skip

KIND = "check-module"
FIELDS = ("path",)
TIMEOUT = 30
TOOLKIT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_BOOT = ("import sys; sys.path.insert(0, sys.argv[1]); "
         "from botvaerk_checks.parts import _check_module_child as c; c.main()")
_CACHE = {}  # (path, source) -> (findings, checks); the child is deterministic, so doctor asks it once


def _env():
    return {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "LANG", "LC_ALL") if k in os.environ}


def inspect(path, source):
    """Run the module in a subprocess. Return (findings, checks), checks being [{"id", "owner"}] collected by the child.
    The child writes its result to a private file; stdout and stderr are discarded and never parsed."""
    key = (path, source)
    if key not in _CACHE:
        _CACHE[key] = _run(path, source)
    return _CACHE[key]


def _run(path, source):
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as out:
        result = os.path.join(out, "result.json")
        try:
            p = subprocess.run([sys.executable, "-I", "-c", _BOOT, TOOLKIT_DIR, result], input=json.dumps({"path": path, "source": source}),
                               text=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=tmp, env=_env(), timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            return [f"Check module '{path}' did not finish within {TIMEOUT} seconds; make it fast and free of waiting."], []
        try:
            with open(result, encoding="utf-8") as f:
                data = json.load(f)
            findings, checks = data["findings"], data["checks"]
            if p.returncode != 0 or not isinstance(findings, list) or not isinstance(checks, list):
                raise ValueError
            res = [str(f) for f in findings], [{"id": str(c["id"]), "owner": str(c["owner"])} for c in checks]
        except (OSError, ValueError, KeyError, TypeError):
            return [f"Check module '{path}' ended the test process without a valid result (exit code {p.returncode}); "
                    "it must not call exit(), sys.exit() or os._exit() while loading or running."], []
    return res


def contract_test(path, source):
    return inspect(path, source)[0]


def module_source(path, root):
    """The trusted source of a check module, or None when it is not executable (not a valid path, missing, or only in the PR)."""
    if not path.startswith(root.project_check_dir + "/") or not path.endswith(".py"):
        return None
    return root.read_code(path)


def check_ids(path, root):
    """Ids of the checks a manifest-declared module registers, taken from the same subprocess as the contract test."""
    source = module_source(path, root)
    return [c["id"] for c in inspect(path, source)[1]] if source is not None else []


def validate(part, root):
    path = part["path"]
    if not path.startswith(root.project_check_dir + "/") or not path.endswith(".py"):
        return [f"Check module '{path}' must be a .py file inside {root.project_check_dir}/."]
    source = root.read_code(path)  # executed code is read from the trusted root only
    if source is None and root.exists(path):
        raise Skip(f"Check module '{path}' was added by this PR, judged after the owner merges; it is not executed before that.")
    if source is None:
        return [f"Check module '{path}' does not exist; create it or remove the part."]
    return contract_test(path, source)
