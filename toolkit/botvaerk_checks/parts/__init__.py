"""Part-kind plug-ins. Each module here exposes KIND, FIELDS (required string fields) and
validate(part, root) -> list[str]; it may also expose validate_group(parts, root) -> list[str].
Adding a kind = adding a file. Nothing else is edited."""
import importlib
import pkgutil


class Skip(Exception):
    """Raised by a validator when its facet cannot be read; the reason is the message."""


def registry():
    kinds = {}
    for m in pkgutil.iter_modules(__path__):
        if m.name.startswith("_"):
            continue
        mod = importlib.import_module(f"{__name__}.{m.name}")
        if mod.KIND in kinds:
            raise ValueError(f"duplicate part kind '{mod.KIND}'")
        kinds[mod.KIND] = mod
    return kinds
