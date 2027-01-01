"""Context loaders, chosen by flag."""
from botvaerk_forge import open_forge

from .fixture import FixtureContext
from .github import ForgeContext, GitHubContext
from .local import LocalContext


def load(kind, **opts):
    if kind == "fixture":
        if not opts.get("fixture"):
            raise ValueError("--fixture FILE is required")
        return FixtureContext.from_file(opts["fixture"])
    if kind in ("github", "forge"):
        if not opts.get("repo") or opts.get("pr") is None:
            raise ValueError(f"--repo O/N and --pr N are required for --context {kind}")
        if kind == "github":
            return GitHubContext(opts["repo"], opts["pr"])
        return ForgeContext(opts["repo"], opts["pr"], open_forge(opts["repo"], configured=opts.get("forge")))
    if kind == "local":
        return LocalContext(base=opts.get("base") or "origin/main", body_file=opts.get("body_file"))
    raise ValueError(f"unknown context '{kind}'")
