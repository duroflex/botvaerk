"""ForgeContext: a Context read from the code host through the Forge interface (`--context forge`).
GitHubContext (`--context github`) is the same context, fixed to GitHub.

Every facet is a lazy property, so a check that only reads `pr` costs one API call.
"""
import functools
import re

from botvaerk_forge import ForgeError, connect, open_forge, reader
from botvaerk_gate import merge_gate

from ..config import Config, Profile
from ..lib.gates import linked_issue_number
from .trust import TrustDefaults

GhError = ForgeError   # the names project checks may already catch


class GhNotFound(ForgeError):
    def __init__(self, message=""):
        super().__init__(404, message)


def gh_json(path):
    """GET one path with the `gh` CLI; what GitHubContext reads with. Raises GhError, GhNotFound on 404."""
    try:
        return connect().raw_get(path)
    except GhError as e:
        if e.status == 404:
            raise GhNotFound(e.message) from None
        raise


def _found(read, *args):
    """read(*args), or None when the host answers 404."""
    try:
        return read(*args)
    except ForgeError as e:
        if e.status != 404:
            raise
        return None


def _object(answer):
    """`answer` when it is a JSON object, else ForgeError: the answer cannot be read."""
    if isinstance(answer, dict):
        return answer
    error = ForgeError(0, f"expected an object, got {type(answer).__name__}")
    error.unreadable = True
    raise error


class ForgeContext(TrustDefaults):
    area_claim = None  # a claim belongs to a local worktree

    def __init__(self, repo, pr_number, forge=None):
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo or ""):
            raise ValueError("--repo must be OWNER/NAME")
        if not isinstance(pr_number, int) or pr_number < 1:
            raise ValueError("--pr must be a positive number")
        self.repo, self.number = repo, pr_number
        self._forge = forge or open_forge(repo)

    @functools.cached_property
    def _pr_raw(self):
        return self._forge.get_pr(self.number)

    @functools.cached_property
    def _head_sha(self):
        return self._pr_raw["head"]["sha"]

    @property
    def head_sha(self):
        return self._head_sha

    can_verify_runs = True

    def run_info(self, owner, repo, run_id):
        """The CI run dict (id, name, path, conclusion, created_at, ...) or None when it does not exist."""
        r = _found(self._forge.for_repo(f"{owner}/{repo}").get_run, run_id)
        return None if r is None else _object(r)

    def thread_texts(self, repo, number):
        """Body and every comment of issue or PR `number` of `repo` (one list of texts), or None when it does not exist."""
        forge = self._forge.for_repo(repo)
        r = _found(forge.get_issue, number)
        if r is None:
            return None
        return [_object(x).get("body") or "" for x in [r, *forge.list_comments(number)]]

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
        r = _found(self._forge.get_issue, n)
        if r is None:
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
            for c in self._forge.list_comments(n):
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
        return self._forge.pr_files(self.number)

    @functools.cached_property
    def changed_files(self):
        out = []
        for f in self._pr_files:
            out.append(f["filename"])
            if f.get("previous_filename"):  # a rename touches both paths
                out.append(f["previous_filename"])
        return out

    def low_risk_problem(self, low, params, entries):
        return merge_gate.low_risk_problem(self._forge, self.number, low, params, entries, self._head_sha)

    @functools.cached_property
    def pr_file_changes(self):
        """The PR's files as GitHub lists them: {filename, status, previous_filename?, patch?} (status added/modified/removed/renamed...;
        patch is the diff against the merge base, which GitHub leaves out for large files)."""
        return [{k: f[k] for k in ("filename", "status", "previous_filename", "patch") if f.get(k)}
                for f in self._pr_files]

    def compare_files(self, base, head):
        """Files changed on `head` since it last took `base` (compare base...head, paged), or None when it cannot be read."""
        files = _found(self._forge.compare_files, base, head)
        if files is None:
            return None
        return [{k: f[k] for k in ("filename", "status", "previous_filename") if f.get(k)} for f in files]

    def reachable_from(self, repo, base, sha):
        """True when `sha` is on branch `base` of `repo` (compare says identical or behind), False when it is not, None when unknown."""
        return self._forge.reachable_from(repo, base, sha)

    @functools.cached_property
    def commits(self):
        """[{sha, author_date}] of the PR's commits (GitHub lists only those not on base; at most 250)."""
        return [{"sha": c.get("sha", ""), "author_date": ((c.get("commit") or {}).get("author") or {}).get("date", "")}
                for c in self._forge.pr_commits(self.number)]

    @functools.cached_property
    def tree(self):
        """Tracked files at the PR head (git tree API); empty if the tree is unavailable or truncated."""
        r = _found(self._forge.get_tree, self._head_sha)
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
        for p in sorted(self._forge.list_prs("open"), key=lambda x: x["number"]):
            if p["number"] == self.number or len(out) >= 20:
                continue
            out[p["number"]] = [f["filename"] for f in self._forge.pr_files(p["number"])]
        return out

    @functools.cached_property
    def check_runs(self):
        runs = self._forge.commit_check_runs(self._head_sha)
        return runs  # raw host fields (id, name, status, conclusion, started_at, completed_at, check_suite, details_url, app)

    @functools.cached_property
    def workflow_runs(self):
        return self._forge.check_runs(self._head_sha)

    def refresh_runs(self):
        """Forget the cached check runs and workflow runs: the next read asks GitHub again (same head sha)."""
        for k in ("check_runs", "workflow_runs"):
            self.__dict__.pop(k, None)

    @functools.cached_property
    def label_events(self):
        out = []
        for n in self._issue_numbers():
            for e in self._forge.issue_events(n):
                if e.get("event") in ("labeled", "unlabeled"):
                    out.append({"label": (e.get("label") or {}).get("name", ""),
                                "actor": (e.get("actor") or {}).get("login", ""),
                                "action": e["event"], "number": n, "_at": e.get("created_at", "")})
        out.sort(key=lambda x: x["_at"])  # chronological across PR and issue
        for x in out:
            del x["_at"]
        return out

    def read(self, path):
        return self._forge.file_content(path, self._head_sha)

    # Trust boundary: config and profile are NEVER read from the PR head (a PR must not judge itself).
    # The runner supplies trusted ones via --trusted-root; these built-in defaults apply otherwise.
    # `read(path)` stays head-based and returns data only.
    config = Config()
    profile = Profile("")


class GitHubContext(ForgeContext):
    def __init__(self, repo, pr_number, gh=None):
        """`gh`: a function(path) -> parsed JSON that replaces `gh_json`; tests inject it."""
        super().__init__(repo, pr_number, reader(repo, gh or gh_json))
