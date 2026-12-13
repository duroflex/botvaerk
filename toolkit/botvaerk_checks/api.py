"""The stable check contract (v1)."""
from dataclasses import dataclass
from enum import Enum
from typing import Optional, Protocol


class Status(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    SKIP = "SKIP"
    WAIVED = "WAIVED"
    WARN = "WARN"  # shown in the summary, never blocks (exit code counts FAIL only)


@dataclass(frozen=True)
class Result:
    check_id: str
    status: Status
    findings: tuple = ()  # one plain sentence each, says how to fix
    evidence: str = ""  # what was looked at (url, path, count)


class Check(Protocol):
    id: str  # "<stage>.<name>"; project ids start "project."
    stage: str  # new | ready | build | validate | deliver | operate | any
    owner: str  # one of roles.ROLE_IDS; the role that owns the rule
    events: frozenset  # subset of {pr, stage-move, release, weekly, main-failure, local}
    requires: frozenset  # facets the check needs

    def run(self, ctx: "Context") -> Result: ...


class Context(Protocol):
    """Read-only view of the world. Implementations: fixture now; github and local later."""

    pr: Optional[dict]
    issue: Optional[dict]
    comments: list
    labels: list  # current label names
    label_events: list  # chronological dicts {label, actor, action}; action "labeled" | "unlabeled" (default "labeled")
    changed_files: list
    tree: list  # sorted repo-relative paths of all tracked files
    diff_stat: dict
    check_runs: list
    open_pr_files: dict  # {number: [paths]} of the other open PRs (GitHub context only; empty elsewhere)
    pr_file_changes: list  # [{filename, status, previous_filename?}] of the PR (GitHub context; empty elsewhere)
    workflow_runs: list  # raw Actions run dicts of the head sha: id, workflow_id, path, name, check_suite_id, run_attempt, status, conclusion
    flow_data: Optional[dict]  # {items, runner_queue}: every open issue and recently closed ones with label events (lib/flow.py); None offline
    profile: object  # config.Profile
    config: object  # config.Config

    def compare_files(self, base: str, head: str) -> Optional[list]: ...  # files changed on head since base; None = unknown

    def read(self, path: str) -> Optional[str]: ...
