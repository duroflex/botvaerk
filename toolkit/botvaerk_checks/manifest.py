"""Load and validate .botvaerk/manifest.json against schema/manifest.v1.json (stdlib only)."""
import json
import os
import re

STAGES = ("new", "ready", "build", "validate", "deliver", "operate")
SUPPORTED_MAJOR = 1
SCHEMA_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "schema", "manifest.v1.json")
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
                errors.append(f"{where}: unknown key '{key}'; allowed: {', '.join(sorted(props))}")
            elif isinstance(extra, dict):
                _check(item, extra, root, f"{where}.{key}", errors)


def _schema_version(data):
    m = re.fullmatch(r"botvaerk-manifest/(\d+)", str(data.get("schema", ""))) if isinstance(data, dict) else None
    if not m:
        raise ManifestError('manifest must be an object with "schema": "botvaerk-manifest/1"')
    major = int(m.group(1))
    if major > SUPPORTED_MAJOR:
        raise NeedsNewerToolkit(
            f"manifest uses schema 'botvaerk-manifest/{major}', but this toolkit only reads major {SUPPORTED_MAJOR}: "
            "this project needs a newer toolkit; update the toolkit ref of the caller workflow")
    if major < SUPPORTED_MAJOR:
        raise ManifestError(f"manifest schema major {major} is older than {SUPPORTED_MAJOR}; run 'doctor --migrate'")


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
    for key in data.get("not_used") or {}:
        if not NOT_USED_KEY.match(key):
            errors.append(f"manifest.not_used: key '{key}' must look like '<kind>:<name>'")
    if errors:
        raise ManifestError("; ".join(errors))
    return data


def loads(text):
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ManifestError(f"manifest is not valid JSON: {e}") from e
    return validate(data)
