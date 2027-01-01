"""FixtureContext: a Context backed by a JSON file (for tests and dry runs)."""
import json
import re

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
        self.commits = d.get("commits", [])  # [{sha, author_date}]
        self.pr_file_changes = d.get("pr_file_changes", [])  # [{filename, status, previous_filename?, patch?}]
        self._compare = d.get("compare_files", {})  # {"base...head": [{filename, status, previous_filename?}]}
        self._reach = d.get("reachable", {})  # {"owner/repo@sha": true|false}; a missing key is unknown
        self.check_runs = d.get("check_runs", [])
        self.workflow_runs = d.get("workflow_runs", [])
        self.label_events = d.get("label_events", [])  # [{label, actor, action}]
        self.config = Config(d.get("config"))
        self.profile = Profile(d.get("profile_text", ""))
        self._files = d.get("files", {})
        # The trusted (base) view. Default: same as the head files (no PR); a fixture sets trusted_files to model a PR that changed them.
        self._trusted = d.get("trusted_files", self._files)
        self.trusted_checks = d.get("trusted_checks")  # None: only the built-in checks are known
        self.head_sha = d.get("head_sha")
        self.area_claim = d.get("area_claim")  # the area claimed in this worktree
        self.checkout_roots = d.get("checkout_roots", [])
        self.repo = d.get("repo", "o/r")
        self._low_risk_problem = d.get("low_risk_problem")  # why the change itself is not low risk; None = it is plain
        self.has_trusted_root = True
        self._threads = d.get("threads", {})  # {"owner/repo#N": [body, comment, ...]}; a missing key is a thread that does not exist
        self._runs = d.get("runs")  # {run id (str): Actions run dict}; None = offline, run links are checked by syntax only

    @classmethod
    def from_file(cls, path):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError(f"fixture {path} must be a JSON object, got {type(data).__name__}")
        return cls(data)

    def low_risk_problem(self, low, params, entries):
        return self._low_risk_problem

    def refresh_runs(self):
        pass  # nothing to fetch

    def compare_files(self, base, head):
        return self._compare.get(f"{base}...{head}")

    def reachable_from(self, repo, base, sha):
        # `base` is a branch in `owner/repo@sha` keys; asked against a commit, the key is `owner/repo@<commit>...<sha>`
        return self._reach.get(f"{repo}@{base}...{sha}" if re.fullmatch(r"[0-9a-f]{40}", base) else f"{repo}@{sha}")

    def read(self, path):
        return self._files.get(path)

    def trusted_read(self, path):
        return self._trusted.get(path)

    def trusted_list(self, prefix):
        return sorted(p for p in self._trusted if p.startswith(prefix))

    @property
    def can_verify_runs(self):
        return self._runs is not None

    def run_info(self, owner, repo, run_id):
        return self._runs.get(str(run_id)) if self._runs is not None else None

    def thread_texts(self, repo, number):
        return self._threads.get(f"{repo}#{number}")
