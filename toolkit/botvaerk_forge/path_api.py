"""Tiny GitHub REST client (standard library only) of the bots in `scripts/`; it takes GitHub paths, not Forge calls.

Api(repo, token, dry_run) offers get / paginate(path, key=None) / post / patch / delete / graphql (queries only).
In dry-run mode
writes are printed and not sent. Tests use a fake with the same methods.
"""
import json
import sys
import urllib.error
import urllib.request


class Api:
    def __init__(self, repo, token, dry_run=False, base="https://api.github.com"):
        self.repo, self.token, self.dry_run, self.base = repo, token, dry_run, base

    def _call(self, method, path, data=None):
        url = path if path.startswith("http") else f"{self.base}/repos/{self.repo}/{path.lstrip('/')}"
        body = json.dumps(data).encode() if data is not None else None
        req = urllib.request.Request(url, data=body, method=method, headers={
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "botvaerk-bot",
        })
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            if e.code == 422 and method == "POST" and path == "labels":
                return None  # label already exists
            raise

    def get(self, path):
        return self._call("GET", path)

    def graphql(self, query, variables):
        """A read-only query: the whole answer, `errors` included. Not a write, so it also runs under dry-run."""
        return self._call("POST", f"{self.base}/graphql", {"query": query, "variables": variables})

    def paginate(self, path, key=None):
        """All pages of a list endpoint; `key` names the list inside an object answer (e.g. "workflow_runs")."""
        out, page = [], 1
        sep = "&" if "?" in path else "?"
        while True:
            chunk = self._call("GET", f"{path}{sep}per_page=100&page={page}")
            if key and isinstance(chunk, dict):
                chunk = chunk.get(key)
            if not chunk or not isinstance(chunk, list):
                return out  # empty body or no list: nothing more
            out += chunk
            if len(chunk) < 100:
                return out
            page += 1

    def _write(self, method, path, data=None):
        if self.dry_run:
            print(f"DRY-RUN {method} {path} {json.dumps(data) if data is not None else ''}", file=sys.stderr)
            return None
        return self._call(method, path, data)

    def post(self, path, data=None):
        return self._write("POST", path, data)

    def patch(self, path, data=None):
        return self._write("PATCH", path, data)

    def delete(self, path):
        return self._write("DELETE", path)
