"""GitHubContext: a Context backed by the GitHub REST API through `gh api`.

Every facet is a lazy property, so a check that only reads `pr` costs one API call.
All network access goes through ONE function, `gh_json(path)`, which tests replace.
"""
import base64
import functools
import json
import re
import subprocess
import urllib.parse
from types import SimpleNamespace

from botvaerk_gate import merge_gate

from ..config import Config, Profile
from ..lib.gates import linked_issue_number
from .trust import TrustDefaults

PER_PAGE = 100


class GhError(RuntimeError):
    pass


class GhNotFound(GhError):
    pass


def gh_json(path):
    """GET one REST path with `gh api` and return the parsed JSON. Raises GhNotFound on 404."""
    p = subprocess.run(["gh", "api", path], capture_output=True, text=True)
    if p.returncode != 0:
        msg = (p.stderr or p.stdout).strip()
        if "404" in msg or "Not Found" in msg:
            raise GhNotFound(msg)
        raise GhError(f"gh api {path} failed: {msg}")
    return json.loads(p.stdout) if p.stdout.strip() else None


class GitHubContext(TrustDefaults):
    area_claim = None  # a claim belongs to a local worktree

    def __init__(self, repo, pr_number, gh=None):
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo or ""):
            raise ValueError("--repo must be OWNER/NAME")
        if not isinstance(pr_number, int) or pr_number < 1:
            raise ValueError("--pr must be a positive number")
        self.repo, self.number = repo, pr_number
        self._gh = gh or gh_json

    def _pages(self, path, key=None):
        out, page = [], 1
        sep = "&" if "?" in path else "?"
        while True:
            data = self._gh(f"{path}{sep}per_page={PER_PAGE}&page={page}")
            items = (data or {}).get(key, []) if key else (data or [])
            out.extend(items)
            if len(items) < PER_PAGE:
                return out
            page += 1

    @functools.cached_property
    def _pr_raw(self):
        return self._gh(f"repos/{self.repo}/pulls/{self.number}")

    @functools.cached_property
    def _head_sha(self):
        return self._pr_raw["head"]["sha"]

    @property
    def head_sha(self):
        return self._head_sha

    can_verify_runs = True

    def run_info(self, owner, repo, run_id):
        """The Actions run dict (id, name, path, conclusion, created_at, ...) or None when it does not exist."""
        try:
            return self._gh(f"repos/{owner}/{repo}/actions/runs/{run_id}")
        except GhNotFound:
            return None

    def thread_texts(self, repo, number):
        """Body and every comment of issue or PR `number` of `repo` (one list of texts), or None when it does not exist."""
        try:
            r = self._gh(f"repos/{repo}/issues/{number}")
        except GhNotFound:
            return None
        return [(r or {}).get("body") or ""] + [c.get("body") or "" for c in self._pages(f"repos/{repo}/issues/{number}/comments")]

    @functools.cached_property
    def pr(self):
        r = self._pr_raw
        return {
            "head_ref": r["head"]["ref"], "base_ref": r["base"]["ref"],
            "title": r.get("title") or "", "body": r.get("body") or "",
            "user": (r.get("user") or {}).get("login", ""),
            "additions": r.get("additions", 0), "deletions": r.get("deletions", 0),
            "labels": [x["name"] for x in r.get("labels", [])],
            "draft": bool(r.get("draft", False)), "mergeable": r.get("mergeable"),
        }

    @functools.cached_property
    def _issue_number(self):
        return linked_issue_number(self.pr["head_ref"], self.pr["body"])

    @functools.cached_property
    def issue(self):
        n = self._issue_number
        if n is None:
            return None
        try:
            r = self._gh(f"repos/{self.repo}/issues/{n}")
        except GhNotFound:
            return None
        parent = (r.get("parent_issue_url") or "").rsplit("/", 1)[-1]
        return {
            "number": r["number"], "title": r.get("title") or "", "body": r.get("body") or "",
            "type": (r.get("type") or {}).get("name"),
            "labels": [x["name"] for x in r.get("labels", [])],
            "assignees": [x["login"] for x in r.get("assignees", [])],
            "parent": int(parent) if parent.isdigit() else None,
        }

    def _issue_numbers(self):
        return [self.number] + ([self._issue_number] if self.issue is not None else [])

    @functools.cached_property
    def comments(self):
        out = []
        sources = [(self.number, "pr")] + ([(self._issue_number, "issue")] if self.issue is not None else [])
        for n, source in sources:
            for c in self._pages(f"repos/{self.repo}/issues/{n}/comments"):
                out.append({"user": (c.get("user") or {}).get("login", ""),
                            "author_association": c.get("author_association", ""),
                            "body": c.get("body") or "", "created_at": c.get("created_at", ""),
                            "url": c.get("html_url", ""), "source": source})
        return out

    @functools.cached_property
    def labels(self):
        """Union of the PR's labels and the linked issue's labels (names, order kept, no duplicates)."""
        names = list(self.pr["labels"]) + (self.issue["labels"] if self.issue else [])
        return list(dict.fromkeys(names))

    @functools.cached_property
    def _pr_files(self):
        return self._pages(f"repos/{self.repo}/pulls/{self.number}/files")

    @functools.cached_property
    def changed_files(self):
        out = []
        for f in self._pr_files:
            out.append(f["filename"])
            if f.get("previous_filename"):  # a rename touches both paths
                out.append(f["previous_filename"])
        return out

    def low_risk_problem(self, low, params, entries):
        api = SimpleNamespace(repo=self.repo, get=lambda path: self._gh(path.lstrip("/")))
        return merge_gate.low_risk_problem(api, self.number, low, params, entries, self._head_sha)

    @functools.cached_property
    def pr_file_changes(self):
        """The PR's files as GitHub lists them: {filename, status, previous_filename?, patch?} (status added/modified/removed/renamed...;
        patch is the diff against the merge base, which GitHub leaves out for large files)."""
        return [{k: f[k] for k in ("filename", "status", "previous_filename", "patch") if f.get(k)}
                for f in self._pr_files]

    def compare_files(self, base, head):
        """Files changed on `head` since it last took `base` (compare base...head, paged), or None when it cannot be read."""
        # compare returns `files` (max 300) on page 1 only; later pages come back empty, so _pages stops there
        try:
            files = self._pages(f"repos/{self.repo}/compare/{base}...{head}", key="files")
        except GhNotFound:
            return None
        return [{k: f[k] for k in ("filename", "status", "previous_filename") if f.get(k)} for f in files]

    def reachable_from(self, repo, base, sha):
        """True when `sha` is on branch `base` of `repo` (compare says identical or behind), False when it is not, None when unknown."""
        try:
            r = self._gh(f"repos/{repo}/compare/{base}...{sha}")
        except GhNotFound:
            return None
        status = (r or {}).get("status")
        return None if status is None else status in ("behind", "identical")

    @functools.cached_property
    def commits(self):
        """[{sha, author_date}] of the PR's commits (GitHub lists only those not on base; at most 250)."""
        return [{"sha": c.get("sha", ""), "author_date": ((c.get("commit") or {}).get("author") or {}).get("date", "")}
                for c in self._pages(f"repos/{self.repo}/pulls/{self.number}/commits")]

    @functools.cached_property
    def tree(self):
        """Tracked files at the PR head (git tree API); empty if the tree is unavailable or truncated."""
        try:
            r = self._gh(f"repos/{self.repo}/git/trees/{self._head_sha}?recursive=1")
        except GhNotFound:
            return []
        if not isinstance(r, dict) or r.get("truncated"):
            return []
        return sorted(e["path"] for e in r.get("tree", []) if e.get("type") == "blob")

    @functools.cached_property
    def diff_stat(self):
        r = self._pr_raw
        return {"additions": r.get("additions", 0), "deletions": r.get("deletions", 0),
                "files": r.get("changed_files", 0),
                "per_file": {f["filename"]: {"additions": f.get("additions", 0), "deletions": f.get("deletions", 0)}
                             for f in self._pr_files}}

    @functools.cached_property
    def open_pr_files(self):
        """{number: [paths]} for the other open PRs of this repo (at most 20, lowest numbers first)."""
        out = {}
        for p in sorted(self._pages(f"repos/{self.repo}/pulls?state=open"), key=lambda x: x["number"]):
            if p["number"] == self.number or len(out) >= 20:
                continue
            out[p["number"]] = [f["filename"] for f in self._pages(f"repos/{self.repo}/pulls/{p['number']}/files")]
        return out

    @functools.cached_property
    def check_runs(self):
        runs = self._pages(f"repos/{self.repo}/commits/{self._head_sha}/check-runs", key="check_runs")
        return runs  # raw GitHub fields (id, name, status, conclusion, started_at, completed_at, check_suite, details_url, app)

    @functools.cached_property
    def workflow_runs(self):
        return self._pages(f"repos/{self.repo}/actions/runs?head_sha={self._head_sha}", key="workflow_runs")

    def refresh_runs(self):
        """Forget the cached check runs and workflow runs: the next read asks GitHub again (same head sha)."""
        for k in ("check_runs", "workflow_runs"):
            self.__dict__.pop(k, None)

    @functools.cached_property
    def label_events(self):
        out = []
        for n in self._issue_numbers():
            for e in self._pages(f"repos/{self.repo}/issues/{n}/events"):
                if e.get("event") in ("labeled", "unlabeled"):
                    out.append({"label": (e.get("label") or {}).get("name", ""),
                                "actor": (e.get("actor") or {}).get("login", ""),
                                "action": e["event"], "number": n, "_at": e.get("created_at", "")})
        out.sort(key=lambda x: x["_at"])  # chronological across PR and issue
        for x in out:
            del x["_at"]
        return out

    def read(self, path):
        try:
            r = self._gh(f"repos/{self.repo}/contents/{urllib.parse.quote(path)}?ref={self._head_sha}")
        except GhNotFound:
            return None
        if not isinstance(r, dict) or r.get("encoding") != "base64":
            return None
        return base64.b64decode(r.get("content", "")).decode("utf-8", errors="replace")

    # Trust boundary: config and profile are NEVER read from the PR head (a PR must not judge itself).
    # The runner supplies trusted ones via --trusted-root; these built-in defaults apply otherwise.
    # `read(path)` stays head-based and returns data only.
    config = Config()
    profile = Profile("")
