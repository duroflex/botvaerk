"""GitHub adapter of the Forge interface. The only place that knows GitHub REST paths."""
import json
import urllib.error
import urllib.parse
import urllib.request

from botvaerk_forge.base import Forge, ForgeError
from botvaerk_gate.gh_rest import ApiError, GhApi


class HttpApi:
    """GhApi-like client that calls api.github.com with a token (urllib, no `gh`). With dry_run, every non-GET call is
    refused locally."""

    def __init__(self, token, repo, dry_run=False, base="https://api.github.com"):
        self.token, self.repo, self.dry_run, self.base = token, repo, dry_run, base

    def request(self, method, path, body=None):
        if self.dry_run and method != "GET":
            raise RuntimeError(f"dry-run: refusing to send {method} {path}")
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "botvaerk-merge-bot",
            "Content-Type": "application/json",
        })
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            raise ApiError(e.code, e.read().decode(errors="replace")[:300]) from None

    def get(self, path):
        return self.request("GET", path)

    def paged(self, path, key=None):
        out, page = [], 1
        sep = "&" if "?" in path else "?"
        while True:
            data = self.get(f"{path}{sep}per_page=100&page={page}")
            items = data.get(key, []) if key else data
            out.extend(items)
            if len(items) < 100:
                return out
            page += 1


class GitHubForge(Forge):
    def __init__(self, repo=None, api=None):
        """`api` is a GhApi-like object (request/get/paged); tests inject a fake, nothing else touches the network."""
        self.api = api or GhApi(repo)
        self.repo = self.api.repo
        self._default_branch = None

    def _call(self, fn, *args):
        try:
            return fn(*args)
        except ApiError as e:
            raise ForgeError(e.status, e.message, e.where) from None

    def get_pr(self, number):
        return self._call(self.api.get, f"/repos/{self.repo}/pulls/{int(number)}")

    def list_prs(self, state="open", base=None, head=None):
        q = f"state={state}" + (f"&base={base}" if base else "") + (f"&head={head}" if head else "")
        return self._call(self.api.paged, f"/repos/{self.repo}/pulls?{q}")

    def pr_files(self, number):
        return self._call(self.api.paged, f"/repos/{self.repo}/pulls/{int(number)}/files")

    def get_issue(self, number):
        return self._call(self.api.get, f"/repos/{self.repo}/issues/{int(number)}")

    def list_comments(self, number):
        return self._call(self.api.paged, f"/repos/{self.repo}/issues/{int(number)}/comments")

    def add_comment(self, number, body):
        return self._call(self.api.request, "POST", f"/repos/{self.repo}/issues/{int(number)}/comments", {"body": body})

    def update_comment(self, comment_id, body):
        return self._call(self.api.request, "PATCH", f"/repos/{self.repo}/issues/comments/{int(comment_id)}",
                          {"body": body})

    def add_labels(self, number, labels):
        return self._call(self.api.request, "POST", f"/repos/{self.repo}/issues/{int(number)}/labels",
                          {"labels": list(labels)})

    def get_commit(self, sha):
        return self._call(self.api.get, f"/repos/{self.repo}/commits/{sha}")

    def check_runs(self, sha):
        return self._call(self.api.paged, f"/repos/{self.repo}/actions/runs?head_sha={sha}", "workflow_runs")

    def default_branch(self):
        if self._default_branch is None:
            self._default_branch = self._call(self.api.get, f"/repos/{self.repo}").get("default_branch")
        return self._default_branch

    def compare(self, base, head):
        return self._call(self.api.get, f"/repos/{self.repo}/compare/{urllib.parse.quote(base, safe='/')}...{head}")

    def list_issues(self, state="open", label=None):
        q = f"state={state}" + (f"&labels={urllib.parse.quote(label)}" if label else "")
        return self._call(self.api.paged, f"/repos/{self.repo}/issues?{q}")

    def run_jobs(self, run_id):
        return self._call(self.api.paged, f"/repos/{self.repo}/actions/runs/{run_id}/jobs", "jobs")

    def remove_label(self, number, label):
        return self._call(self.api.request, "DELETE",
                          f"/repos/{self.repo}/issues/{int(number)}/labels/{urllib.parse.quote(label, safe='')}")

    def close_issue(self, number, reason="completed"):
        return self._call(self.api.request, "PATCH", f"/repos/{self.repo}/issues/{int(number)}",
                          {"state": "closed", "state_reason": reason})

    def merge_pr(self, number, method, sha):
        return self._call(self.api.request, "PUT", f"/repos/{self.repo}/pulls/{int(number)}/merge",
                          {"merge_method": method, "sha": sha})

    def dispatch_workflow(self, workflow, ref):
        return self._call(self.api.request, "POST", f"/repos/{self.repo}/actions/workflows/{workflow}/dispatches",
                          {"ref": ref})
