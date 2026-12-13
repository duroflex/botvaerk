"""Release report: facts of the landed PRs (read-only REST) and a plain-words Markdown report for the person who approves the release.

Standard library only. `gather(api, pr_numbers, cfg)` -> list of facts, `render(facts, cfg)` -> Markdown. See toolkit/docs/release-report.md."""
from .config import load_config
from .collect import gather
from .markdown import render

__all__ = ["gather", "render", "load_config"]
