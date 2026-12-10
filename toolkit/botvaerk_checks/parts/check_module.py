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


def _env():
    return {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "LANG", "LC_ALL") if k in os.environ}


def contract_test(path, source):
    """Return findings from running the module in a subprocess; any abnormal end is a finding."""
    with tempfile.TemporaryDirectory() as tmp:
        try:
            p = subprocess.run([sys.executable, "-I", "-c", _BOOT, TOOLKIT_DIR], input=json.dumps({"path": path, "source": source}),
                               capture_output=True, text=True, cwd=tmp, env=_env(), timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            return [f"Check module '{path}' did not finish within {TIMEOUT} seconds; make it fast and free of waiting."]
    lines = p.stdout.strip().splitlines()
    try:
        findings = json.loads(lines[-1])["findings"]
        if p.returncode != 0 or not isinstance(findings, list):
            raise ValueError
        return [str(f) for f in findings]
    except (IndexError, ValueError, KeyError, TypeError):
        return [f"Check module '{path}' ended the test process without a valid result (exit code {p.returncode}); "
                "it must not call exit(), sys.exit() or os._exit() while loading or running."]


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
