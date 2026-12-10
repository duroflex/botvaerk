"""FixtureContext: a Context backed by a JSON file (for tests and dry runs)."""
import json

from ..config import Config, Profile


class FixtureContext:
    def __init__(self, data=None):
        d = data or {}
        self.pr = d.get("pr")
        self.issue = d.get("issue")
        self.comments = d.get("comments", [])
        self.labels = d.get("labels", [])
        self.changed_files = d.get("changed_files", [])
        self.tree = sorted(d.get("tree", []))
        self.diff_stat = d.get("diff_stat", {})
        self.open_pr_files = d.get("open_pr_files", {})  # {"<number>": [paths]} of the other open PRs
        self.check_runs = d.get("check_runs", [])
        self.workflow_runs = d.get("workflow_runs", [])
        self.label_events = d.get("label_events", [])  # [{label, actor, action}]
        self.config = Config(d.get("config"))
        self.profile = Profile(d.get("profile_text", ""))
        self._files = d.get("files", {})

    @classmethod
    def from_file(cls, path):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError(f"fixture {path} must be a JSON object, got {type(data).__name__}")
        return cls(data)

    def read(self, path):
        return self._files.get(path)
