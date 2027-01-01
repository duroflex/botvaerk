#!/usr/bin/env python3
"""GitHub client of the adapter that uses the `gh` CLI. Standard library only.

GitHubForge takes an `api` object (request/get/paged) so unit tests inject a fake and never touch the network.
Auth is whatever `gh` has: in Actions that is GH_TOKEN = the per-run GITHUB_TOKEN. GraphQL is never used.
"""
import json
import os
import re
import subprocess


class ApiError(Exception):
    def __init__(self, status, message="", where="", unreadable=False):
        super().__init__(f"{where}: HTTP {status}: {message}" if where else f"HTTP {status}: {message}")
        self.status = status
        self.message = message
        self.unreadable = unreadable
        self.where = where   # "GET repos/o/r/...": which call failed
        self.reason = self.url = ""
        self.rate_limited = False


class GhApi:
    def __init__(self, repo=None, run=subprocess.run, timeout=120, dry_run=False, gh="gh"):
        self.repo = repo or os.environ.get("GH_REPO") or os.environ.get("GITHUB_REPOSITORY", "")
        self._run = run
        self.timeout = timeout   # seconds per call
        self.dry_run = dry_run
        self.gh = gh

    def request(self, method, path, body=None):
        """Return the parsed JSON answer ({} for an empty one). `{repo}` in path is filled in."""
        path = path.replace("{repo}", self.repo)
        where = f"{method} {path}"
        if self.dry_run and method != "GET":
            raise RuntimeError(f"dry-run: refusing to send {where}")
        cmd = [self.gh, "api", "-X", method, path]
        if body is not None:
            cmd += ["--input", "-"]
        try:
            out = self._run(cmd, input=json.dumps(body) if body is not None else None,
                            capture_output=True, text=True, timeout=self.timeout)
        except (subprocess.SubprocessError, OSError) as e:
            raise ApiError(0, str(e)[:200], where) from None
        if out.returncode != 0:
            err = (out.stderr or out.stdout or "").strip()
            m = re.search(r"HTTP (\d{3})", err)
            raise ApiError(int(m.group(1)) if m else 0, err[:300], where)
        try:
            return json.loads(out.stdout) if out.stdout.strip() else {}
        except ValueError as e:
            raise ApiError(0, f"bad JSON: {e}", where, unreadable=True) from None

    def send(self, path, fields=None, payload=None, include=False):
        """`gh api [-i] path` with string `fields` or a JSON `payload` (a POST), else a GET. Returns the finished process."""
        if self.dry_run and (fields or payload is not None):
            raise RuntimeError(f"dry-run: refusing to send POST {path}")
        cmd = [self.gh, "api"] + (["-i"] if include else []) + [path]
        stdin = None
        if payload is not None:
            cmd += ["--input", "-"]
            stdin = json.dumps(payload)
        for k, v in (fields or {}).items():
            cmd += ["-f", f"{k}={v}"]
        return self._run(cmd, capture_output=True, text=True, input=stdin)

    def get(self, path):
        return self.request("GET", path)

    def paged(self, path, key=None):
        """All items of a list endpoint (`key` for answers shaped {key: [...]})."""
        sep = "&" if "?" in path else "?"
        out, page = [], 1
        while True:
            data = self.request("GET", f"{path}{sep}per_page=100&page={page}")
            items = (data.get(key) if isinstance(data, dict) else None) if key else data
            if not isinstance(items, list):
                raise ApiError(0, f"{path}: expected a list", unreadable=True)
            out.extend(items)
            if len(items) < 100:
                return out
            page += 1
