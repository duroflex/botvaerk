"""Forge seam (ADR 0285): Botvaerk talks to the code host through the small `Forge` interface.

  base      the `Forge` interface and `ForgeError`
  github    `GitHubForge`, the only adapter (built on botvaerk_gate.gh_rest), and `HttpApi`, its token client
  fake      `FakeForge`, in-memory, for offline tests

Standard library only. Items (PRs, issues, comments, runs) are plain dicts in the GitHub REST shape for now;
a second adapter will map its own answers to that shape.
"""
from botvaerk_forge.base import Forge, ForgeError  # noqa: F401
from botvaerk_forge.github import GitHubForge, HttpApi  # noqa: F401
