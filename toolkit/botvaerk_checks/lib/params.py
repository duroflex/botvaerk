"""Typed reads of a check's params; a wrong type is a clear config error, never a crash or a silent default."""
import math


class ParamError(ValueError):
    pass


def _bad(check_id, key, want, value):
    return ParamError(f"config error: param '{key}' of {check_id} in .botvaerk/config.json must be {want}, got {value!r}")


def str_list(check_id, params, key, default):
    """A list of non-empty strings; absent, null or empty gives `default`. A bare string is an error."""
    value = params.get(key)
    if value is None:
        return default
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
        raise _bad(check_id, key, "a list of non-empty strings", value)
    return value or default


def number(check_id, params, key, default):
    value = params.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise _bad(check_id, key, "a number", value)
    return value


def flag(check_id, params, key):
    value = params.get(key, False)
    if not isinstance(value, bool):
        raise _bad(check_id, key, "true or false", value)
    return value
