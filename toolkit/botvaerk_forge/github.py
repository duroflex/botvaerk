"""GitHub adapter of the Forge interface. The only place that knows GitHub REST paths."""
import base64
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

from botvaerk_forge.base import Forge, ForgeError, Reply
from botvaerk_forge.client import ApiError, GhApi

# GitHub lists at most 250 commits and 300 files per compare; at the limit the list may be cut
COMPARE_COMMIT_LIMIT = 250
COMPARE_FILE_LIMIT = 300


class _SameHostAuth(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new and urllib.parse.urlsplit(newurl)[:2] != urllib.parse.urlsplit(req.full_url)[:2]:
            new.remove_header("Authorization")
        return new


def api_error(e):
    """The ApiError of an HTTPError, with what callers need to report it and to know a rate limit."""
    text = e.read().decode(errors="replace") if e.fp else ""
    error = ApiError(e.code, text[:300])
    error.reason, error.url = str(e.reason), e.url or ""
    headers, said = e.headers or {}, text.lower()
    error.rate_limited = e.code == 429 or (e.code == 403 and bool(
        headers.get("Retry-After") or str(headers.get("X-RateLimit-Remaining", "")).strip() == "0"
        or "secondary rate limit" in said or "rate limit exceeded" in said))
    return error


def _list(data, path, key=None):
    """The list of one page (`key`: inside an object), else ApiError: the answer cannot be read."""
    items = (data.get(key) if isinstance(data, dict) else None) if key else data
    if not isinstance(items, list):
        raise ApiError(0, f"{path}: expected a list", unreadable=True)
    return items


class HttpApi:
    """GhApi-like client that calls api.github.com with a token (urllib, no `gh`). With dry_run, every non-GET call is
    refused locally; with `preview` too, it is printed and skipped instead."""

    def __init__(self, token, repo, dry_run=False, base="https://api.github.com", preview=False):
        self.token, self.repo, self.dry_run, self.base, self.preview = token, repo, dry_run, base, preview

    def _url(self, path):
        """`path` is always read as a path under `base`, never as a URL or a host."""
        return f"{self.base}/{path.lstrip('/')}"

    def request(self, method, path, body=None):
        query = path == "/graphql" and str((body or {}).get("query", "")).startswith("query")  # reads only
        if self.dry_run and method != "GET" and not query:
            if not self.preview:
                raise RuntimeError(f"dry-run: refusing to send {method} {path}")
            short = path.lstrip("/").removeprefix(f"repos/{self.repo}/")
            print(f"DRY-RUN {method} {short} {json.dumps(body) if body is not None else ''}", file=sys.stderr)
            return None
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self._url(path), data=data, method=method,
                                     headers=self._headers("application/vnd.github+json"))
        try:
            with urllib.request.build_opener(_SameHostAuth).open(req, timeout=30) as r:
                raw = r.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            with e:
                raise api_error(e) from None

    def _headers(self, accept):
        headers = {"Accept": accept, "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "botvaerk-merge-bot",
                   "Content-Type": "application/json"}
        if self.token:   # none: only public repositories answer
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def download(self, path):
        """The bytes of a binary GET, such as a release asset. The token does not follow a redirect to another host."""
        req = urllib.request.Request(self._url(path), headers=self._headers("application/octet-stream"))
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
            items = _list(self.get(f"{path}{sep}per_page=100&page={page}"), path, key)
            out.extend(items)
            if len(items) < 100:
                return out
            page += 1


class ReadApi:
    """Read-only client over one function `get(path)` (the path has no leading slash)."""

    def __init__(self, repo, get):
        self.repo, self._get = repo, get

    def request(self, method, path, body=None):
        if method != "GET":
            raise RuntimeError(f"read-only: refusing to send {method} {path}")
        return self.get(path)

    def get(self, path):
        return self._get(path.lstrip("/"))

    def paged(self, path, key=None):
        out, page = [], 1
        sep = "&" if "?" in path else "?"
        while True:
            items = _list(self.get(f"{path}{sep}per_page=100&page={page}"), path, key)
            out.extend(items)
            if len(items) < 100:
                return out
            page += 1


def reader(repo, get):
    """A read-only forge over `get(path)`."""
    return GitHubForge(api=ReadApi(repo, get))


def connect(repo=None, token=None, dry_run=False, timeout=120, gh="gh", preview=False):
    """The GitHub factory of `open_forge`. No token at all: the `gh` CLI and its sign-in. A token, also "" (anonymous): HTTP."""
    if token is None:
        return GitHubForge(api=GhApi(repo, dry_run=dry_run, timeout=timeout, gh=gh))
    return GitHubForge(api=HttpApi(token, repo, dry_run, preview=preview))


def login_token():
    """GITHUB_TOKEN or GH_TOKEN, else the token `gh` is signed in with, else ""."""
    t = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if t:
        return t
    try:
        return subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


class GitHubForge(Forge):
    def __init__(self, repo=None, api=None):
        """`api` is a GhApi-like object (request/get/paged); tests inject a fake, nothing else touches the network."""
        self.api = api or GhApi(repo)
        self.repo = self.api.repo
        self.dry_run = getattr(self.api, "dry_run", False)
        self._default_branch = None

    def _object(self, path, key=None, kind=None):
        """GET `path`; ForgeError unless the answer is a filled object (holding a `kind` under `key`)."""
        answer = self._call(self.api.get, path)
        if not isinstance(answer, dict) or not answer or key and (not isinstance(answer.get(key), kind) or answer[key] == ""):
            raise ForgeError(0, f"unexpected answer{f', no {key}' if key else ''}", f"GET {path}")
        return answer

    def _call(self, fn, *args):
        try:
            return fn(*args)
        except ApiError as e:
            error = ForgeError(e.status, e.message, e.where)
            error.unreadable = e.unreadable
            error.reason, error.url, error.rate_limited = e.reason, e.url, e.rate_limited
            raise error from None

    def for_repo(self, repo):
        other = GitHubForge(api=self.api)
        other.repo = repo
        return other

    def get_pr(self, number):
        return self._object(f"/repos/{self.repo}/pulls/{int(number)}")

    def list_prs(self, state="open", base=None, head=None):
        q = f"state={state}" + "".join(f"&{k}={urllib.parse.quote(v, safe='/:')}" for k, v in (("base", base), ("head", head)) if v)
        return self._call(self.api.paged, f"/repos/{self.repo}/pulls?{q}")

    def pr_files(self, number):
        return self._call(self.api.paged, f"/repos/{self.repo}/pulls/{int(number)}/files")

    def pr_url(self, number):
        return f"https://github.com/{self.repo}/pull/{int(number)}"

    def repo_comments(self):
        return self._call(self.api.paged, f"/repos/{self.repo}/issues/comments")

    def queued_runs(self):
        d = self._call(self.api.get, f"/repos/{self.repo}/actions/runs?status=queued&per_page=100") or {}
        return d.get("total_count"), d.get("workflow_runs") or []

    def get_issue(self, number):
        return self._object(f"/repos/{self.repo}/issues/{int(number)}")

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
        return self._object(f"/repos/{self.repo}/commits/{sha}")

    def check_runs(self, sha):
        return self._call(self.api.paged, f"/repos/{self.repo}/actions/runs?head_sha={sha}", "workflow_runs")

    def commit_check_runs(self, sha, first_page_only=False):
        path = f"/repos/{self.repo}/commits/{sha}/check-runs"
        if first_page_only:
            return self._call(self.api.get, path + "?per_page=100").get("check_runs", [])
        return self._call(self.api.paged, path, "check_runs")

    def default_branch(self):
        if self._default_branch is None:
            self._default_branch = self._object(f"/repos/{self.repo}", "default_branch", str)["default_branch"]
        return self._default_branch

    def compare(self, base, head, counts_only=False):
        path = f"/repos/{self.repo}/compare/{urllib.parse.quote(base, safe='/')}...{head}"
        return self._object(path + "?per_page=1", "ahead_by", int) if counts_only else self._call(self.api.get, path)

    def reachable_from(self, repo, branch, sha):
        try:
            status = self._call(self.api.get, f"/repos/{repo}/compare/{branch}...{sha}?per_page=1").get("status")
        except ForgeError as e:
            if e.status == 404:
                return None
            raise
        return None if status is None else status in ("behind", "identical")

    def list_issues(self, state="open", label=None, since=None):
        q = f"state={state}" + (f"&labels={urllib.parse.quote(label, safe='')}" if label else "") + (f"&since={since}" if since else "")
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
                          {"title": title, **({"labels": list(labels)} if labels else {}), "body": body})

    def file_text(self, path, ref=None):
        at = f"?ref={urllib.parse.quote(ref, safe='/')}" if ref else ""
        try:
            item = self._call(self.api.get, f"/repos/{self.repo}/contents/{urllib.parse.quote(path)}{at}")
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

    def list_runs(self, status, created=None):
        q = f"status={urllib.parse.quote(status, safe='')}" + (f"&created={created[0]}..{created[1]}" if created else "")
        return self._call(self.api.paged, f"/repos/{self.repo}/actions/runs?{q}", "workflow_runs")

    def get_run(self, run_id):
        return self._call(self.api.get, f"/repos/{self.repo}/actions/runs/{int(run_id)}")

    def cancel_run(self, run_id):
        return self._call(self.api.request, "POST", f"/repos/{self.repo}/actions/runs/{int(run_id)}/cancel")

    def rerun_run(self, run_id):
        return self._call(self.api.request, "POST", f"/repos/{self.repo}/actions/runs/{int(run_id)}/rerun")

    def raw_get(self, path):
        return self._call(self.api.get, path)

    def required_status_checks(self, branch):
        names = set()
        for rule in self.raw_get(f"repos/{self.repo}/rules/branches/{branch}"):
            if rule.get("type") == "required_status_checks":
                names.update(c["context"] for c in rule.get("parameters", {}).get("required_status_checks", []))
        try:
            prot = self.raw_get(f"repos/{self.repo}/branches/{branch}/protection/required_status_checks")
            names.update(prot.get("contexts", []))
            names.update(c["context"] for c in prot.get("checks", []))
        except RuntimeError:
            pass  # no classic protection (404) or not readable: rulesets alone may be the truth
        return sorted(names)

    def issue_timeline(self, number):
        return self._call(self.api.paged, f"/repos/{self.repo}/issues/{int(number)}/timeline")

    def parent_issue(self, number):
        return self._call(self.api.get, f"/repos/{self.repo}/issues/{int(number)}/parent")

    def pr_commits(self, number):
        return self._call(self.api.paged, f"/repos/{self.repo}/pulls/{int(number)}/commits")

    def pr_commit_shas(self, number):
        shas, page = [], 1
        while True:
            d = self._call(self.api.get, f"/repos/{self.repo}/pulls/{int(number)}/commits?per_page=100&page={page}")
            if not isinstance(d, list):
                raise ValueError("unexpected commit list")
            shas += [str((c or {}).get("sha") or "") for c in d]
            if len(d) < 100:
                return shas
            page += 1
            if page > 3:
                raise ValueError("PR has too many commits")

    def merge_base(self, base, head):
        d = self._call(self.api.get, f"/repos/{self.repo}/compare/{base}...{head}?per_page=1")
        return d["merge_base_commit"]["sha"]

    def compare_full(self, base, head):
        commits, files, page, base_sha, merge_base = [], [], 1, None, None
        while True:
            d = self._call(self.api.get, f"/repos/{self.repo}/compare/{base}...{head}?per_page=100&page={page}")
            c, f = d.get("commits"), d.get("files") or []
            if not isinstance(c, list) or not isinstance(f, list):
                raise ValueError("unexpected compare answer")
            if page == 1:
                base_sha = (d.get("base_commit") or {}).get("sha")
                merge_base = (d.get("merge_base_commit") or {}).get("sha")
            commits += c
            files += f
            if len(c) < 100 and len(f) < 100:
                break
            page += 1
            if page > 10:
                raise ValueError("compare too large")
        total = d.get("total_commits")
        if len(commits) >= COMPARE_COMMIT_LIMIT or len(files) >= COMPARE_FILE_LIMIT or (isinstance(total, int) and total > len(commits)):
            raise ValueError("compare list is truncated")
        return commits, files, d.get("status"), base_sha, merge_base

    def compare_files(self, base, head):
        # compare returns `files` (max 300) on page 1 only
        path = f"/repos/{self.repo}/compare/{base}...{head}?per_page=100&page=1"
        return self._call(_list, self._call(self.api.get, path), path, "files")

    def branch_commit(self, branch):
        ref = self._call(self.api.get, f"/repos/{self.repo}/git/ref/heads/{urllib.parse.quote(branch, safe='/')}")
        obj = ref.get("object") or {}
        return (obj.get("sha") or "") if obj.get("type", "commit") == "commit" else ""

    def blob(self, sha):
        d = self._call(self.api.get, f"/repos/{self.repo}/git/blobs/{sha}")
        if d.get("encoding") != "base64":
            raise ValueError("unexpected blob answer")
        return base64.b64decode(d["content"])

    def file_content(self, path, ref):
        try:
            item = self._call(self.api.get, f"/repos/{self.repo}/contents/{urllib.parse.quote(path)}?ref={ref}")
        except ForgeError as e:
            if e.status == 404:
                return None
            raise
        if not isinstance(item, dict) or item.get("encoding") != "base64":
            return None
        return base64.b64decode(item.get("content", "")).decode("utf-8", errors="replace")

    def _pages(self, path, stop=None, max_pages=None):
        out, page, sep = [], 1, ("&" if "?" in path else "?")
        while True:
            chunk = self._call(_list, self.raw_get(f"{path}{sep}per_page=100&page={page}"), path)
            out += chunk
            if len(chunk) < 100 or page == max_pages or (stop and any(stop(x) for x in chunk)):
                return out
            page += 1

    def recent_closed_prs(self, stop=None, max_pages=None):
        return self._pages(f"repos/{self.repo}/pulls?state=closed&sort=updated&direction=desc", stop, max_pages)

    def branch_commits(self, branch, since, until):
        return self._pages(f"repos/{self.repo}/commits?sha={branch}&since={since}&until={until}")

    def commit_statuses(self, ref):
        return self.raw_get(f"repos/{self.repo}/commits/{ref}/status").get("statuses", [])

    # Tags go through the `gh` CLI (GhApi.send): the answers to a refused write are part of what the caller shows.
    def _target(self, path):
        r = self._call(self.api.send, path)
        if r.returncode == 0:
            try:
                return json.loads(r.stdout).get("object") or {}
            except ValueError:
                raise ForgeError(0, f"unreadable answer for {path}: {r.stdout[:200]!r}") from None
        if "HTTP 404" in r.stderr:
            return None
        raise ForgeError(0, f"gh api {path} failed (exit {r.returncode}): {(r.stderr or r.stdout).strip()[:300]}")

    def tag_ref(self, tag):
        return self._target(f"repos/{self.repo}/git/ref/tags/{tag}")

    def tag_object(self, sha):
        return self._target(f"repos/{self.repo}/git/tags/{sha}")

    def _reply(self, r, with_headers=False):
        status, head, body = None, (), r.stdout or ""
        if with_headers:
            m = re.match(r"HTTP/\S+\s+(\d{3})", body.lstrip())
            status = int(m.group(1)) if m else None
            top, _, body = body.replace("\r\n", "\n").partition("\n\n")
            head = tuple(top.split("\n"))
        return Reply(r.returncode == 0, status, head, body, r.stderr or "")

    def _create_ref(self, tag, sha, include=False):
        return self._call(self.api.send, f"repos/{self.repo}/git/refs", {"ref": f"refs/tags/{tag}", "sha": sha}, None, include)

    def create_tag(self, tag, sha, with_headers=False):
        return self._reply(self._create_ref(tag, sha, with_headers), with_headers)

    def create_annotated_tag(self, tag, sha):
        r = self._call(self.api.send, f"repos/{self.repo}/git/tags", None,
                       {"tag": tag, "message": tag, "object": sha, "type": "commit"})
        if r.returncode != 0:
            return Reply(False, error=f"creating the tag object failed: {(r.stderr or r.stdout).strip()}")
        try:
            obj = json.loads(r.stdout)["sha"]
        except (ValueError, KeyError, TypeError):
            return Reply(False, error="unreadable tag object answer")
        r = self._create_ref(tag, obj)
        if r.returncode != 0:
            return Reply(False, error=f"creating the ref failed: {(r.stderr or r.stdout).strip()}")
        return Reply(True)

    def create_prerelease(self, tag, sha, title, notes):
        r = self._call(self.api.send, f"repos/{self.repo}/releases", None, {
            "tag_name": tag, "target_commitish": sha, "name": title, "draft": False, "prerelease": True,
            "generate_release_notes": False, "body": notes})
        return Reply(r.returncode == 0, body=r.stdout or "", error=r.stderr or "")

    def get_branch(self, name):
        return self._object(f"/repos/{self.repo}/branches/{urllib.parse.quote(name, safe='/')}", "commit", dict)

    def branch_names(self):
        return [b["name"] for b in self._call(self.api.paged, f"/repos/{self.repo}/branches")]

    def list_artifacts(self):
        return self._call(self.api.paged, f"/repos/{self.repo}/actions/artifacts", "artifacts")

    def delete_artifact(self, artifact_id):
        return self._call(self.api.request, "DELETE", f"/repos/{self.repo}/actions/artifacts/{int(artifact_id)}")

    def delete_run(self, run_id):
        return self._call(self.api.request, "DELETE", f"/repos/{self.repo}/actions/runs/{int(run_id)}")

    def delete_run_logs(self, run_id):
        return self._call(self.api.request, "DELETE", f"/repos/{self.repo}/actions/runs/{int(run_id)}/logs")

    def list_labels(self):
        return self._call(self.api.paged, f"/repos/{self.repo}/labels")

    def create_label(self, name, color, description=""):
        body = {"name": name, "color": color, **({"description": description} if description else {})}
        try:
            self._call(self.api.request, "POST", f"/repos/{self.repo}/labels", body)
        except ForgeError as e:
            if e.status != 422:   # 422: it exists already
                raise

    def delete_label(self, name):
        return self._call(self.api.request, "DELETE", f"/repos/{self.repo}/labels/{urllib.parse.quote(name, safe='')}")

    def reopen_issue(self, number):
        return self._call(self.api.request, "PATCH", f"/repos/{self.repo}/issues/{int(number)}", {"state": "open"})

    def commit_prs(self, sha):
        path = f"/repos/{self.repo}/commits/{sha}/pulls"
        return self._call(_list, self._call(self.api.get, path), path)

    def pr_body_edited_at(self, number):
        owner, name = self.repo.split("/")
        answer = self._call(self.api.request, "POST", "/graphql", {
            "query": "query($owner: String!, $name: String!, $number: Int!) { repository(owner: $owner, name: $name) { pullRequest(number: $number) { lastEditedAt } } }",
            "variables": {"owner": owner, "name": name, "number": number}})
        if answer.get("errors"):
            raise ValueError(answer["errors"])
        return answer["data"]["repository"]["pullRequest"]["lastEditedAt"]
