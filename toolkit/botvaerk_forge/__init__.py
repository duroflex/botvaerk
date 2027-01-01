"""Forge seam (ADR 0285): Botvaerk talks to the code host through the small `Forge` interface.

  base        the `Forge` interface and `ForgeError`
  github      `GitHubForge`, the only adapter, and `HttpApi`, its token client
  client      its client on the `gh` CLI
  app_token   mints the GitHub App token for the merge bot's pushes
  fake        `FakeForge`, in-memory, for offline tests
  ci          what a CI job tells a script (repository, token, event) and its summary, outputs and log commands

Open the forge with `open_forge`. Standard library only. Items (PRs, issues, comments, runs) are plain dicts in the GitHub
REST shape for now; a second adapter will map its own answers to that shape.
"""
import os

from botvaerk_forge.base import Forge, ForgeError, Reply  # noqa: F401
from botvaerk_forge.github import GitHubForge, HttpApi, connect, login_token, reader  # noqa: F401

FORGES = {"github": connect}   # name -> factory(repo, token, dry_run, **options)


class UnknownForge(ForgeError):
    def __str__(self):
        return self.message


def forge_name(name=None, configured=None, env=None):
    """`name`, else BOTVAERK_FORGE, else `configured` (the key `forge` of the trusted config), else "github".
    An unknown name raises UnknownForge."""
    env = os.environ if env is None else env
    name = name or env.get("BOTVAERK_FORGE") or configured or "github"
    if name not in FORGES:
        raise UnknownForge(0, f"unknown forge '{name}' (from the caller, BOTVAERK_FORGE or the config key `forge`); "
                              f"known: {', '.join(sorted(FORGES))}")
    return name


def open_forge(repo=None, token=None, dry_run=False, name=None, configured=None, **options):
    """The forge a project uses, named by `forge_name`. An unknown name raises ForgeError."""
    return FORGES[forge_name(name, configured)](repo, token, dry_run, **options)


def mint_push_token():
    """The token for the merge bot's pushes (a GitHub App token today), or an exit code; see app_token.main."""
    from botvaerk_forge import app_token
    return app_token.main()


def as_forge(api):
    """`api` itself when it is a Forge, else the GitHub adapter around that client (anything with get, paged and repo)."""
    return api if isinstance(api, Forge) else GitHubForge(api=api)
