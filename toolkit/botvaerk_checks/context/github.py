"""GitHubContext: a Context backed by the GitHub REST API through `gh api`.

Every facet is a lazy property, so a check that only reads `pr` costs one API call.
All network access goes through ONE function, `gh_json(path)`, which tests replace.
"""
import base64
import functools
import json
import re
import subprocess

from ..config import Config, Profile

PER_PAGE = 100
BRANCH_ISSUE = re.compile(r"^claude/[A-Za-z]+-(\d+)(?:-|$)")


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


class GitHubContext:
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

    @functools.cached_property
    def pr(self):
        r = self._pr_raw
        return {
            "head_ref": r["head"]["ref"], "base_ref": r["base"]["ref"],
            "title": r.get("title") or "", "body": r.get("body") or "",
            "user": (r.get("user") or {}).get("login", ""),
            "additions": r.get("additions", 0), "deletions": r.get("deletions", 0),
            "labels": [x["name"] for x in r.get("labels", [])],
        }

    @functools.cached_property
    def _issue_number(self):
        m = BRANCH_ISSUE.match(self.pr["head_ref"])
        return int(m.group(1)) if m else None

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
        for n in self._issue_numbers():
            for c in self._pages(f"repos/{self.repo}/issues/{n}/comments"):
                out.append({"user": (c.get("user") or {}).get("login", ""), "body": c.get("body") or "",
                            "created_at": c.get("created_at", ""), "url": c.get("html_url", "")})
        return out

    @functools.cached_property
    def labels(self):
        return list(self.pr["labels"])

    @functools.cached_property
    def changed_files(self):
        return [f["filename"] for f in self._pages(f"repos/{self.repo}/pulls/{self.number}/files")]

    @functools.cached_property
    def diff_stat(self):
        r = self._pr_raw
        return {"additions": r.get("additions", 0), "deletions": r.get("deletions", 0),
                "files": r.get("changed_files", 0)}

    @functools.cached_property
    def check_runs(self):
        runs = self._pages(f"repos/{self.repo}/commits/{self._head_sha}/check-runs", key="check_runs")
        return [{"name": r["name"], "status": r.get("status"), "conclusion": r.get("conclusion")} for r in runs]

    @functools.cached_property
    def label_events(self):
        out = []
        for n in self._issue_numbers():
            for e in self._pages(f"repos/{self.repo}/issues/{n}/events"):
                if e.get("event") in ("labeled", "unlabeled"):
                    out.append({"label": (e.get("label") or {}).get("name", ""),
                                "actor": (e.get("actor") or {}).get("login", ""),
                                "action": e["event"], "_at": e.get("created_at", "")})
        out.sort(key=lambda x: x["_at"])  # chronological across PR and issue
        for x in out:
            del x["_at"]
        return out

    def read(self, path):
        try:
            r = self._gh(f"repos/{self.repo}/contents/{path}?ref={self._head_sha}")
        except GhNotFound:
            return None
        if not isinstance(r, dict) or r.get("encoding") != "base64":
            return None
        return base64.b64decode(r.get("content", "")).decode("utf-8", errors="replace")

    @functools.cached_property
    def config(self):
        text = self.read(".botvaerk/config.json")
        return Config(json.loads(text) if text else None)

    @functools.cached_property
    def profile(self):
        return Profile(self.read(".botvaerk/profile.md") or "")
