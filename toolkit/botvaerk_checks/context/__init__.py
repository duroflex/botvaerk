"""Context loaders, chosen by flag."""
from .fixture import FixtureContext


def load(kind, **opts):
    if kind == "fixture":
        if not opts.get("fixture"):
            raise SystemExit("error: --fixture FILE is required")
        return FixtureContext.from_file(opts["fixture"])
    if kind in ("github", "local"):
        raise SystemExit(f"error: context '{kind}' is not yet implemented")
    raise SystemExit(f"error: unknown context '{kind}'")
