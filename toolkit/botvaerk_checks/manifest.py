"""Load and validate .botvaerk/manifest.json against schema/manifest.v1.json (stdlib only)."""
import json
import os
import re

from . import strict_json

STAGES = ("new", "ready", "build", "validate", "deliver", "operate")
SUPPORTED_MAJOR = 1
NEWER_HINT = "; if this manifest was written for a newer toolkit, update the toolkit ref"
SCHEMA_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "schema", "manifest.v1.json")
# Coverage switches that are not part kinds, e.g. "inventory:coverage" (doctor, step coverage).
EXTRA_NOT_USED_KINDS = {"inventory"}
NOT_USED_KEY = re.compile(r"^[a-z][a-z-]*:.+$")


class ManifestError(ValueError):
    pass


class NeedsNewerToolkit(ManifestError):
    pass


_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool}


def _check(value, schema, root, where, errors):
    """The small subset of JSON Schema the manifest schema uses."""
    if "$ref" in schema:
        schema = root[schema["$ref"].rsplit("/", 1)[1]]
    want = schema.get("type")
    if want and not isinstance(value, _TYPES[want]):
        errors.append(f"{where}: must be {want}, got {type(value).__name__}")
        return
    if isinstance(value, str):
        if len(value.strip()) < schema.get("minLength", 0):
            errors.append(f"{where}: must not be empty")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{where}: '{value}' does not match {schema['pattern']}")
    if isinstance(value, list):
        for i, item in enumerate(value):
            _check(item, schema.get("items", {}), root, f"{where}[{i}]", errors)
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{where}: missing required key '{key}'")
        extra = schema.get("additionalProperties", True)
        for key, item in value.items():
            if key in props:
                _check(item, props[key], root, f"{where}.{key}", errors)
            elif extra is False:
                errors.append(f"{where}: unknown key '{key}'; allowed: {', '.join(sorted(props))}"
                              + (NEWER_HINT if where in ("manifest", "manifest.stages") else ""))
            elif isinstance(extra, dict):
                _check(item, extra, root, f"{where}.{key}", errors)


def _schema_version(data):
    m = re.fullmatch(r"botvaerk-manifest/([1-9]\d*)", str(data.get("schema", ""))) if isinstance(data, dict) else None
    if not m:
        raise ManifestError('manifest must be an object with "schema": "botvaerk-manifest/1"')
    major = int(m.group(1))
    if major > SUPPORTED_MAJOR:
        raise NeedsNewerToolkit(
            f"manifest uses schema 'botvaerk-manifest/{major}', but this toolkit only reads major {SUPPORTED_MAJOR}: "
            "this project needs a newer toolkit; update the toolkit ref of the caller workflow")


def _not_used_errors(data):
    from . import parts as parts_pkg  # late: the registry imports part modules
    kinds = parts_pkg.registry()
    declared = set()
    for p in data.get("parts") or []:
        mod = kinds.get(p.get("kind")) if isinstance(p, dict) else None
        ident = next((str(p[f]) for f in (mod.FIELDS if mod else ()) if f in p), None)
        if ident is not None:
            declared.add(f"{p['kind']}:{ident}")
    errors = []
    for key in data.get("not_used") or {}:
        if not NOT_USED_KEY.match(key):
            errors.append(f"manifest.not_used: key '{key}' must look like '<kind>:<name>'")
            continue
        prefix = key.split(":", 1)[0]
        if prefix not in kinds and prefix not in EXTRA_NOT_USED_KINDS:
            errors.append(f"manifest.not_used: key '{key}' has unknown kind '{prefix}'; known: "
                          f"{', '.join(sorted(set(kinds) | EXTRA_NOT_USED_KINDS))}" + NEWER_HINT)
        if key in declared:
            errors.append(f"manifest.not_used: '{key}' is also declared in parts; remove one of them")
    return errors


def validate(data):
    """Return the manifest dict or raise ManifestError listing every problem."""
    _schema_version(data)
    with open(SCHEMA_FILE, encoding="utf-8") as f:
        schema = json.load(f)
    errors = []
    _check(data, schema, schema, "manifest", errors)
    for stage, spec in (data.get("stages") or {}).items():
        if isinstance(spec, dict) and spec.get("used") is False and not str(spec.get("reason", "")).strip():
            errors.append(f"manifest.stages.{stage}: 'used' is false, so a 'reason' is required")
    errors += _not_used_errors(data)
    if errors:
        raise ManifestError("; ".join(errors))
    return data


def loads(text):
    try:
        data = strict_json.loads(text)
    except ValueError as e:
        raise ManifestError(f"manifest is not valid JSON: {e}") from e
    return validate(data)


def read_text(path, root=None):
    """Read a manifest file; with root, refuse a path that resolves outside it (symlinks followed)."""
    if root is not None:
        real, base = os.path.realpath(path), os.path.realpath(root)
        if real != base and not real.startswith(base + os.sep):
            raise ManifestError(f"manifest '{path}' resolves outside the project root ({real}); remove the symlink")
    with open(path, encoding="utf-8") as f:
        return f.read()


def load(path, root=None):
    return loads(read_text(path, root))
