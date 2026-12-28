#!/usr/bin/env python3
"""Render the ops runner template for one repository. Stdlib only.

  python3 render.py params.json out_dir               writes the files under out_dir
  python3 render.py --check params.json project_dir   compares them with the project's copies; exit 1 if one differs

Every parameter is matched against its own pattern before it reaches YAML, CEL, Python or shell; unknown, missing or
repeated keys are refused. Exit 2: bad parameters or usage.
"""
import ipaddress
import json
import re
import sys
from pathlib import Path

TEMPLATES = Path(__file__).resolve().parent / "templates"

# template name -> where the file goes unless params "paths" says otherwise. workflow.yml goes to "workflow_path".
DEFAULT_PATHS = {
    "ops_run.py": "scripts/ops_run.py",
    "ops-runner-setup.sh": "scripts/ops-runner-setup.sh",
    "github-oidc-auth.yaml": "ops/github-oidc-auth.yaml",
    "rbac.yaml": "ops/rbac.yaml",
    "admission.yaml": "ops/admission.yaml",
    "runner-values.yaml": "ops/runner-values.yaml",
    "networkpolicy.yaml": "ops/networkpolicy.yaml",
    "job-networkpolicy.yaml": "ops/job-networkpolicy.yaml",   # only when job_namespaces is not empty
}
NAMES = ["workflow.yml", *DEFAULT_PATHS]

WORD = r"[a-z]([-a-z0-9]{0,61}[a-z0-9])?"   # a k8s namespace or name; starts with a letter
NUMBER = r"[1-9][0-9]{0,19}"
PATH_PART = r"[A-Za-z0-9_.-]+"
YAML_WORDS = {"null", "true", "false", "yes", "no", "on", "off", "y", "n"}   # YAML reads these as no string
# the keys a template writes into YAML without quotes
BARE_IN_YAML = ("audience", "pool", "runner_namespace", "github_config_secret", "controller_service_account",
                "argo_namespace", "priority_class", "image_pull_secret", "protected_namespaces", "job_namespaces")
# key -> pattern of the string, or of each item of the list
STRINGS = {
    "repository": r"[A-Za-z0-9]([A-Za-z0-9-]{0,38})/[A-Za-z0-9_.-]{1,100}",
    "repository_id": NUMBER,
    "owner_id": NUMBER,
    "trunk": r"[A-Za-z0-9]([A-Za-z0-9._/-]{0,100}[A-Za-z0-9])?",
    "workflow_path": r"\.github/workflows/[a-z0-9][a-z0-9-]{0,100}\.yml",
    "audience": r"[A-Za-z][A-Za-z0-9._:/-]{0,100}[A-Za-z0-9]",
    "pool": WORD,
    "runner_namespace": WORD,
    "runner_image": r"[a-z0-9][a-z0-9._/-]*(:[A-Za-z0-9_][A-Za-z0-9._-]*)?@sha256:[0-9a-f]{64}",
    "github_config_secret": WORD,
    "controller_service_account": rf"{WORD}/{WORD}",
}
# optional key -> (default, pattern)
OPTIONAL = {
    "workflow_name": ("Env: Ops", r"[A-Za-z0-9]([A-Za-z0-9 _-]{0,40}: )?[A-Za-z0-9 _-]{0,60}[A-Za-z0-9]"),
    "username": ("github:ops", r"(?!system:)[a-z][a-z0-9-]{0,30}:[a-z][a-z0-9-]{0,30}"),
    "argo_namespace": ("argocd", WORD),
    "probe_namespace": ("default", WORD),
    "api_service_ip": ("10.43.0.1", r"[0-9]{1,3}(\.[0-9]{1,3}){3}"),
    "priority_class": ("", rf"({WORD})?"),
    "image_pull_secret": ("", rf"({WORD})?"),
}
LISTS = {
    "protected_namespaces": WORD,
    "job_namespaces": WORD,                                   # optional, empty
    "restart_only_service_accounts": rf"{WORD}/{WORD}",       # optional: held to "restart only" like the ops user
    "secrets_to_copy": rf"{WORD}/{WORD}",                     # optional: namespace/name, copied by the setup script
}
REQUIRED = [*STRINGS, "protected_namespaces"]


class Invalid(Exception):
    pass


def _no_duplicates(pairs):
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise Invalid("a key is given twice")
    return dict(pairs)


def _match(key, pattern, value):
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise Invalid(f"{key}: {value!r} is not allowed (pattern {pattern})")


def _yaml_string(key, value):
    if not value[:1].isalpha() or value.lower() in YAML_WORDS:
        raise Invalid(f"{key}: {value!r} is not allowed (YAML would not read it as a string)")


def _path(key, value):
    _match(key, rf"{PATH_PART}(/{PATH_PART})*", value)
    if any(p in (".", "..", ".git") or p.startswith("-") for p in value.split("/")):
        raise Invalid(f"{key}: {value!r} must stay inside the project")


def validate(params):
    """params (dict) -> the same with defaults filled in. Raises Invalid."""
    if not isinstance(params, dict):
        raise Invalid("the parameter file must hold one object")
    unknown = set(params) - {*STRINGS, *OPTIONAL, *LISTS, "paths", "skip"}
    missing = set(REQUIRED) - set(params)
    if unknown or missing:
        raise Invalid(f"unknown keys {sorted(unknown)}, missing keys {sorted(missing)}")
    out = {k: params.get(k, default) for k, (default, _) in OPTIONAL.items()}
    for key, pattern in STRINGS.items():
        _match(key, pattern, params[key])
        out[key] = params[key]
    for key, (_, pattern) in OPTIONAL.items():
        _match(key, pattern, out[key])
    for key, pattern in LISTS.items():
        items = params.get(key, [])
        if not isinstance(items, list):
            raise Invalid(f"{key} must be a list")
        for item in items:
            _match(key, pattern, item)
        if len(set(items)) != len(items):
            raise Invalid(f"{key}: an item is given twice")
        out[key] = items

    for key in BARE_IN_YAML:
        value = out[key]
        for part in value if isinstance(value, list) else value.split("/"):
            if part:   # empty: an optional line that is left out
                _yaml_string(key, part)
    _yaml_string("workflow_path", out["workflow_path"].rsplit("/", 1)[1][:-len(".yml")])   # the concurrency group

    if ".." in out["trunk"] or "//" in out["trunk"]:
        raise Invalid("trunk is not a branch name")
    try:
        ipaddress.IPv4Address(out["api_service_ip"])
    except ValueError:
        raise Invalid("api_service_ip is not an IPv4 address")
    protected = out["protected_namespaces"]
    for must in ("kube-system", out["argo_namespace"]):
        if must not in protected:
            raise Invalid(f"protected_namespaces must contain {must}")
    if out["runner_namespace"] in protected:
        raise Invalid("runner_namespace must not be a protected namespace")
    closed = {*protected, out["runner_namespace"]}
    if closed & set(out["job_namespaces"]):
        raise Invalid("job_namespaces must not contain a protected namespace or the runner namespace")
    if out["probe_namespace"] in closed | set(out["job_namespaces"]):
        raise Invalid("probe_namespace must be outside protected, runner and job namespaces")

    paths, skip = params.get("paths", {}), params.get("skip", [])
    if not isinstance(paths, dict) or set(paths) - set(DEFAULT_PATHS):
        raise Invalid(f"paths maps these names to paths: {sorted(DEFAULT_PATHS)} (the workflow goes to workflow_path)")
    for key, value in paths.items():
        _path(f"paths.{key}", value)
        if value.startswith(".github/workflows/"):
            raise Invalid(f"paths.{key}: not a workflow")
    if not isinstance(skip, list) or not all(isinstance(s, str) and s in NAMES for s in skip):
        raise Invalid(f"skip may list these names: {NAMES}")
    out["paths"] = {**DEFAULT_PATHS, **paths, "workflow.yml": out["workflow_path"]}
    if len(set(out["paths"].values())) != len(out["paths"]):
        raise Invalid("two files have the same path")
    out["skip"] = skip
    return out


def load(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=_no_duplicates)
    except (OSError, ValueError) as e:
        raise Invalid(f"cannot read {path}: {e}")
    return validate(data)


def _cel(items):
    return ", ".join(f"'{i}'" for i in items)


def _words(items):
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " or " + items[-1]


def _py(items):
    return "(" + ", ".join(f'"{i}"' for i in items) + ("," if len(items) == 1 else "") + ")"


def values(p):
    """Every @@TOKEN@@ of the templates, built from validated parameters."""
    protected, jobs, paths = p["protected_namespaces"], p["job_namespaces"], p["paths"]
    workflow_file = p["workflow_path"].rsplit("/", 1)[1]
    accounts = ["system:serviceaccount:" + a.replace("/", ":") for a in p["restart_only_service_accounts"]]
    controller = p["controller_service_account"].split("/")
    out = {k.upper(): v for k, v in p.items() if isinstance(v, str)}
    out.update(
        WORKFLOW_FILE=workflow_file,
        CONCURRENCY_GROUP=workflow_file[:-len(".yml")],
        PROTECTED_CEL=_cel(protected),
        PROTECTED_OR=_words(protected),
        PROTECTED_SORTED_CEL=_cel(sorted(protected)),
        PROTECTED_SORTED_OR=_words(sorted(protected)),
        PROTECTED_PY=_py(protected),
        JOBS_CEL=_cel(jobs),
        JOBS_TEXT=", ".join(jobs) or "empty today",
        JOBS_PY=_py(jobs),
        RESTART_ONLY_USERS=_cel([p["username"], *accounts]),
        CONTROLLER_NAMESPACE=controller[0],
        CONTROLLER_NAME=controller[1],
        PRIORITY_CLASS_LINE=f"    priorityClassName: {p['priority_class']}\n" if p["priority_class"] else "",
        PULL_SECRET_LINE=f"    imagePullSecrets: [{{ name: {p['image_pull_secret']} }}]\n" if p["image_pull_secret"] else "",
        SCRIPT_PATH=paths["ops_run.py"],
        AUTH_PATH=paths["github-oidc-auth.yaml"],
        SETUP_PATH=paths["ops-runner-setup.sh"],
        SETUP_UP="/".join([".."] * paths["ops-runner-setup.sh"].count("/")) or ".",
        COPY_SECRET_LINES="\n".join("copy_secret " + s.replace("/", " ") for s in p["secrets_to_copy"]),
    )
    return out


def _fill(name, tokens):
    text = (TEMPLATES / f"{name}.tmpl").read_text(encoding="utf-8")
    return re.sub(r"@@([A-Z_]+)@@", lambda m: tokens[m[1]], text)   # one pass: a value is never expanded again


def render(p):
    """validated params -> {template name: (path in the project, text)}, without the skipped ones."""
    tokens, out = values(p), {}
    for name in NAMES:
        if name in p["skip"]:
            continue
        if name == "job-networkpolicy.yaml":
            if not p["job_namespaces"]:
                continue
            text = "# Rendered by Botvaerk examples/ops-runner: Job pods reach the cluster DNS and nothing else.\n" + "---\n".join(
                _fill(name, {**tokens, "JOB_NAMESPACE": ns}) for ns in p["job_namespaces"])
        else:
            text = _fill(name, tokens)
        out[name] = (p["paths"][name], text)
    return out


def differences(files, project):
    """[(template name, path, "differs" | "missing")] for the files that are not byte for byte the rendered ones."""
    out = []
    for name, (path, text) in files.items():
        target = Path(project) / path
        if not target.is_file():
            out.append((name, path, "missing"))
        elif target.read_bytes() != text.encode():
            out.append((name, path, "differs"))
    return out


def main(argv):
    check = argv[:1] == ["--check"]
    args = argv[1:] if check else argv
    if len(args) != 2 or any(a.startswith("-") for a in args):
        print(__doc__, file=sys.stderr)
        return 2
    try:
        params = load(args[0])
    except Invalid as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    files = render(params)
    if check:
        found = differences(files, args[1])
        for name, path, how in found:
            print(f"{how}: {name} ({path})")
        print(f"{len(files) - len(found)} of {len(files)} files match" +
              (f"; skipped: {', '.join(params['skip'])}" if params["skip"] else ""))
        return 1 if found else 0
    for path, text in files.values():
        target = Path(args[1]) / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode())
        print(f"wrote {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
