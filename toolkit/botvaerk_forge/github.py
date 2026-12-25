"""GitHub adapter of the Forge interface. The only place that knows GitHub REST paths."""
import base64
import json
import urllib.error
import urllib.parse
import urllib.request

from botvaerk_forge.base import Forge, ForgeError
from botvaerk_gate.gh_rest import ApiError, GhApi


class _SameHostAuth(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new and urllib.parse.urlsplit(newurl)[:2] != urllib.parse.urlsplit(req.full_url)[:2]:
            new.remove_header("Authorization")
        return new


class HttpApi:
    """GhApi-like client that calls api.github.com with a token (urllib, no `gh`). With dry_run, every non-GET call is
    refused locally."""

    def __init__(self, token, repo, dry_run=False, base="https://api.github.com"):
        self.token, self.repo, self.dry_run, self.base = token, repo, dry_run, base

    def request(self, method, path, body=None):
        if self.dry_run and method != "GET":
            raise RuntimeError(f"dry-run: refusing to send {method} {path}")
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers=self._headers("application/vnd.github+json"))
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            with e:
                raise ApiError(e.code, e.read().decode(errors="replace")[:300]) from None

    def _headers(self, accept):
        headers = {"Accept": accept, "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "botvaerk-merge-bot",
                   "Content-Type": "application/json"}
        if self.token:   # none: only public repositories answer
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def download(self, path):
        """The bytes of a binary GET, such as a release asset. The token does not follow a redirect to another host."""
        req = urllib.request.Request(self.base + path, headers=self._headers("application/octet-stream"))
        try:
            with urllib.request.build_opener(_SameHostAuth).open(req, timeout=120) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            with e:
                raise ApiError(e.code, e.read().decode(errors="replace")[:300], f"GET {path}") from None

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
        self.dry_run = getattr(self.api, "dry_run", False)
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

    def commit_check_runs(self, sha):
        return self._call(self.api.paged, f"/repos/{self.repo}/commits/{sha}/check-runs", "check_runs")

    def default_branch(self):
        if self._default_branch is None:
            self._default_branch = self._call(self.api.get, f"/repos/{self.repo}").get("default_branch")
        return self._default_branch

    def compare(self, base, head):
        return self._call(self.api.get, f"/repos/{self.repo}/compare/{urllib.parse.quote(base, safe='/')}...{head}")

    def reachable_from(self, repo, branch, sha):
        try:
            status = self._call(self.api.get, f"/repos/{repo}/compare/{branch}...{sha}?per_page=1").get("status")
        except ForgeError as e:
            if e.status == 404:
                return None
            raise
        return None if status is None else status in ("behind", "identical")

    def list_issues(self, state="open", label=None):
        q = f"state={state}" + (f"&labels={urllib.parse.quote(label)}" if label else "")
        return self._call(self.api.paged, f"/repos/{self.repo}/issues?{q}")

    def run_jobs(self, run_id):
        return self._call(self.api.paged, f"/repos/{self.repo}/actions/runs/{run_id}/jobs", "jobs")

    def issue_events(self, number):
        return self._call(self.api.paged, f"/repos/{self.repo}/issues/{int(number)}/events")

    def remove_label(self, number, label):
        return self._call(self.api.request, "DELETE",
                          f"/repos/{self.repo}/issues/{int(number)}/labels/{urllib.parse.quote(label, safe='')}")

    def close_issue(self, number, reason="completed"):
        return self._call(self.api.request, "PATCH", f"/repos/{self.repo}/issues/{int(number)}",
                          {"state": "closed", "state_reason": reason})

    def merge_pr(self, number, method, sha):
        return self._call(self.api.request, "PUT", f"/repos/{self.repo}/pulls/{int(number)}/merge",
                          {"merge_method": method, "sha": sha})

    def dispatch_workflow(self, workflow, ref, inputs=None):
        body = {"ref": ref, **({"inputs": dict(inputs)} if inputs else {})}
        return self._call(self.api.request, "POST",
                          f"/repos/{self.repo}/actions/workflows/{urllib.parse.quote(workflow, safe='')}/dispatches", body)

    def branch_sha(self, branch):
        return self._call(self.api.get, f"/repos/{self.repo}/git/ref/heads/{branch}")["object"]["sha"]

    def create_branch(self, name, sha):
        return self._call(self.api.request, "POST", f"/repos/{self.repo}/git/refs", {"ref": f"refs/heads/{name}", "sha": sha})

    def delete_branch(self, name):
        return self._call(self.api.request, "DELETE", f"/repos/{self.repo}/git/refs/heads/{name}")

    def list_branches(self, prefix):
        refs = self._call(self.api.paged, f"/repos/{self.repo}/git/matching-refs/heads/{prefix}")
        return [r["ref"].removeprefix("refs/heads/") for r in refs]

    def move_branch(self, branch, sha, force=False):
        return self._call(self.api.request, "PATCH", f"/repos/{self.repo}/git/refs/heads/{branch}",
                          {"sha": sha, "force": force})

    def merge_branch(self, base, head, message):
        return self._call(self.api.request, "POST", f"/repos/{self.repo}/merges",
                          {"base": base, "head": head, "commit_message": message})

    def update_pr_branch(self, number, expected_sha):
        return self._call(self.api.request, "PUT", f"/repos/{self.repo}/pulls/{int(number)}/update-branch",
                          {"expected_head_sha": expected_sha})

    def convert_to_draft(self, pr):
        if not pr.get("node_id"):
            raise RuntimeError(f"PR {pr['number']} has no node_id; cannot convert to draft")
        resp = self._call(self.api.request, "POST", "/graphql", {
            "query": "mutation($id:ID!){convertPullRequestToDraft(input:{pullRequestId:$id}){pullRequest{isDraft}}}",
            "variables": {"id": pr["node_id"]}})
        if resp.get("errors") or not (((resp.get("data") or {}).get("convertPullRequestToDraft") or {})
                                      .get("pullRequest") or {}).get("isDraft"):
            # GraphQL answers HTTP 200 with errors: never report "converted" when it was not
            raise ForgeError(200, str(resp.get("errors") or resp), "convertPullRequestToDraft")

    def close_pr(self, number):
        return self._call(self.api.request, "PATCH", f"/repos/{self.repo}/pulls/{int(number)}", {"state": "closed"})

    def create_issue(self, title, body, labels=None):
        return self._call(self.api.request, "POST", f"/repos/{self.repo}/issues",
                          {"title": title, "body": body, **({"labels": list(labels)} if labels else {})})

    def file_text(self, path, ref):
        try:
            item = self._call(self.api.get,
                              f"/repos/{self.repo}/contents/{urllib.parse.quote(path)}?ref={urllib.parse.quote(ref, safe='/')}")
        except ForgeError as e:
            if e.status == 404:
                return None
            raise
        return base64.b64decode(item.get("content") or "").decode("utf-8", "replace")

    def get_tree(self, sha):
        return self._call(self.api.get, f"/repos/{self.repo}/git/trees/{sha}?recursive=1")

    def create_tree(self, base_tree, entries):
        return self._call(self.api.request, "POST", f"/repos/{self.repo}/git/trees",
                          {"base_tree": base_tree, "tree": entries})

    def create_commit(self, message, tree, parents):
        return self._call(self.api.request, "POST", f"/repos/{self.repo}/git/commits",
                          {"message": message, "tree": tree, "parents": list(parents)})

    def release_by_tag(self, tag):
        parts = tag.split("/")
        if {"", ".", ".."} & set(parts):
            raise ForgeError(0, f"not a valid tag: {tag!r}", "release_by_tag")
        quoted = "/".join(urllib.parse.quote(part, safe="") for part in parts)
        return self._call(self.api.get, f"/repos/{self.repo}/releases/tags/{quoted}")

    def release_assets(self, release_id):
        return self._call(self.api.paged, f"/repos/{self.repo}/releases/{int(release_id)}/assets")

    def asset_bytes(self, asset_id):
        return self._call(self.api.download, f"/repos/{self.repo}/releases/assets/{int(asset_id)}")

    def rerun_failed_jobs(self, run_id):
        return self._call(self.api.request, "POST", f"/repos/{self.repo}/actions/runs/{run_id}/rerun-failed-jobs")

    def list_runs(self, status):
        return self._call(self.api.paged, f"/repos/{self.repo}/actions/runs?status={urllib.parse.quote(status, safe='')}",
                          "workflow_runs")

    def get_run(self, run_id):
        return self._call(self.api.get, f"/repos/{self.repo}/actions/runs/{int(run_id)}")

    def cancel_run(self, run_id):
        return self._call(self.api.request, "POST", f"/repos/{self.repo}/actions/runs/{int(run_id)}/cancel")

    def rerun_run(self, run_id):
        return self._call(self.api.request, "POST", f"/repos/{self.repo}/actions/runs/{int(run_id)}/rerun")
