"""Context loaders, chosen by flag."""
from .fixture import FixtureContext


def load(kind, **opts):
    if kind == "fixture":
        if not opts.get("fixture"):
            raise ValueError("--fixture FILE is required")
        return FixtureContext.from_file(opts["fixture"])
    if kind in ("github", "local"):
        raise ValueError(f"context '{kind}' is not yet implemented")
    raise ValueError(f"unknown context '{kind}'")
