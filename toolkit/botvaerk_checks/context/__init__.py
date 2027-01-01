"""Context loaders, chosen by flag."""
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
        return (GitHubContext if kind == "github" else ForgeContext)(opts["repo"], opts["pr"])
    if kind == "local":
        return LocalContext(base=opts.get("base") or "origin/main", body_file=opts.get("body_file"))
    raise ValueError(f"unknown context '{kind}'")
