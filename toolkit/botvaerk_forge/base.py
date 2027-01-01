"""The Forge interface: the calls Botvaerk makes on a code host. Add a method only when a module needs it."""
from typing import NamedTuple, Optional


class ForgeError(RuntimeError):
    """A forge call failed. `status` is the HTTP status (0 = no answer), `where` names the call."""

    unreadable = False   # True: the host answered, but not with anything that can be read

    def __init__(self, status, message="", where=""):
        super().__init__(f"{where}: HTTP {status}: {message}" if where else f"HTTP {status}: {message}")
        self.status = status
        self.message = message
        self.where = where

    reason = url = ""       # the status text and address of the failed request, when the client knows them
    rate_limited = False    # True: the host refused because too many calls were made

    def brief(self):
        """"HTTP Error 404: Not Found" when the status text is known, else the whole error."""
        return f"HTTP Error {self.status}: {self.reason}" if self.reason else str(self)


class Reply(NamedTuple):
    """The host's answer to a write whose refusal the caller wants to show or act on."""
    ok: bool
    status: Optional[int] = None   # HTTP status, when the answer was asked for with its headers
    head: tuple = ()               # the status line, then the header lines
    body: str = ""
    error: str = ""                # what the client said


class Forge:
    def for_repo(self, repo):
        """The same forge and sign-in, reading the repository `repo` ("owner/name")."""
        raise NotImplementedError

    repo = ""   # the repository this forge talks to, as "owner/name"
    dry_run = False   # True: the client refuses every write locally (GETs only)

    def get_pr(self, number):
        raise NotImplementedError

    def list_prs(self, state="open", base=None, head=None):
        raise NotImplementedError

    def pr_files(self, number):
        raise NotImplementedError

    def get_issue(self, number):
        raise NotImplementedError

    def list_comments(self, number):
        raise NotImplementedError

    def add_comment(self, number, body):
        raise NotImplementedError

    def update_comment(self, comment_id, body):
        raise NotImplementedError

    def add_labels(self, number, labels):
        raise NotImplementedError

    def get_commit(self, sha):
        raise NotImplementedError

    def check_runs(self, sha):
        """CI workflow runs for a commit."""
        raise NotImplementedError

    def commit_check_runs(self, sha, first_page_only=False):
        """Check runs (one per job or app check) of a commit; unlike check_runs this needs `checks: read`.
        `first_page_only` reads no more than the first 100."""
        raise NotImplementedError

    def default_branch(self):
        """Name of the repository's default branch (read once, then cached)."""
        raise NotImplementedError

    def reachable_from(self, repo, branch, sha):
        """True when `sha` is on `branch` of `repo` (any readable repository), False when it is not, None when unknown."""
        raise NotImplementedError

    def compare(self, base, head, counts_only=False):
        """How `head` relates to `base`: a dict with `status` (identical|ahead|behind|diverged) and `ahead_by`.
        `counts_only` asks for as little of the commit and file lists as the host allows."""
        raise NotImplementedError

    def list_issues(self, state="open", label=None):
        """Issues and PRs (a PR has a `pull_request` key), optionally only those carrying `label`."""
        raise NotImplementedError

    def run_jobs(self, run_id):
        """Jobs of one CI workflow run."""
        raise NotImplementedError

    def issue_events(self, number):
        """Events of an issue or PR (labeled, ready_for_review, ...), oldest first."""
        raise NotImplementedError

    def remove_label(self, number, label):
        raise NotImplementedError

    def close_issue(self, number, reason="completed"):
        raise NotImplementedError

    def merge_pr(self, number, method, sha):
        """Merge PR `number` with `method` (squash|merge); fails if its head is no longer `sha`."""
        raise NotImplementedError

    def dispatch_workflow(self, workflow, ref, inputs=None):
        """Start the workflow file `workflow` on branch `ref`, with the string `inputs` if given."""
        raise NotImplementedError

    def branch_sha(self, branch):
        """Tip commit sha of `branch`."""
        raise NotImplementedError

    def create_branch(self, name, sha):
        raise NotImplementedError

    def delete_branch(self, name):
        raise NotImplementedError

    def list_branches(self, prefix):
        """Names of the branches whose name starts with `prefix`."""
        raise NotImplementedError

    def move_branch(self, branch, sha, force=False):
        """Point `branch` at `sha`; without `force` it fails unless that is a fast-forward."""
        raise NotImplementedError

    def merge_branch(self, base, head, message):
        """Merge `head` into branch `base` with a merge commit; fails with 409 on a conflict."""
        raise NotImplementedError

    def update_pr_branch(self, number, expected_sha):
        """Merge the base into the head branch of PR `number`; fails if its head is no longer `expected_sha`."""
        raise NotImplementedError

    def convert_to_draft(self, pr):
        """Turn the open PR `pr` (a PR dict) into a draft."""
        raise NotImplementedError

    def close_pr(self, number):
        raise NotImplementedError

    def create_issue(self, title, body, labels=None):
        raise NotImplementedError

    def file_text(self, path, ref):
        """Text of the file `path` at `ref`, or None if it does not exist there."""
        raise NotImplementedError

    def get_tree(self, sha):
        """The whole tree `sha`, listed recursively: a dict with `tree` (entries with path, mode, type, sha) and `truncated`."""
        raise NotImplementedError

    def create_tree(self, base_tree, entries):
        raise NotImplementedError

    def create_commit(self, message, tree, parents):
        raise NotImplementedError

    def release_by_tag(self, tag):
        """The published release with tag `tag`."""
        raise NotImplementedError

    def release_assets(self, release_id):
        """All assets of a release, as dicts with `id` and `name`."""
        raise NotImplementedError

    def asset_bytes(self, asset_id):
        """The content of one release asset."""
        raise NotImplementedError

    def rerun_failed_jobs(self, run_id):
        raise NotImplementedError

    def list_runs(self, status, created=None):
        """CI workflow runs of the repository that are in `status` (queued, in_progress, ...), optionally only those
        created between the two dates `created` = (first, last)."""
        raise NotImplementedError

    def get_run(self, run_id):
        """One CI workflow run, at its latest attempt."""
        raise NotImplementedError

    def cancel_run(self, run_id):
        """Ask to cancel a run; 409 when it already ended."""
        raise NotImplementedError

    def rerun_run(self, run_id):
        """Run every job of a finished run again."""
        raise NotImplementedError

    def raw_get(self, path):
        """Parsed answer of a read-only GET in the host's own API; only for project checks (`root.api`)."""
        raise NotImplementedError

    def required_status_checks(self, branch):
        """Names of the status checks that `branch` requires."""
        raise NotImplementedError

    def issue_timeline(self, number):
        raise NotImplementedError

    def parent_issue(self, number):
        """The parent issue of `number`; ForgeError 404 when it has none."""
        raise NotImplementedError

    def pr_commits(self, number):
        """The commits of a PR that are not on its base."""
        raise NotImplementedError

    def pr_commit_shas(self, number):
        """The shas of `pr_commits`, read strictly: raises ValueError on an odd or too long answer."""
        raise NotImplementedError

    def merge_base(self, base, head):
        """Sha of the merge base of two commits."""
        raise NotImplementedError

    def compare_full(self, base, head):
        """(commits, files, status, base commit sha, merge base sha) of base...head; raises ValueError when a list is cut."""
        raise NotImplementedError

    def compare_files(self, base, head):
        """The files changed on `head` since it last took `base`."""
        raise NotImplementedError

    def branch_commit(self, branch):
        """Sha of the commit at the tip of `branch` (a tag of that name never counts), or "" when it is not a commit."""
        raise NotImplementedError

    def blob(self, sha):
        """The bytes of blob `sha`."""
        raise NotImplementedError

    def file_content(self, path, ref):
        """Text of the regular file `path` at `ref`, or None when there is none or its content is not given."""
        raise NotImplementedError

    def recent_closed_prs(self, stop=None, max_pages=None):
        """Closed PRs, the most recently updated first, no further page once `stop(pr)` is true on one."""
        raise NotImplementedError

    def branch_commits(self, branch, since, until):
        """Commits of `branch` made between two UTC times, as "YYYY-MM-DDTHH:MM:SSZ"."""
        raise NotImplementedError

    def commit_statuses(self, ref):
        """Commit statuses (not check runs) of a commit or branch: dicts with `context` and `state`."""
        raise NotImplementedError

    def tag_ref(self, tag):
        """What the tag `tag` points at, as {"type": "commit"|"tag"|..., "sha"}, or None when there is no such tag."""
        raise NotImplementedError

    def tag_object(self, sha):
        """What the annotated tag object `sha` points at, like tag_ref, or None."""
        raise NotImplementedError

    def create_tag(self, tag, sha, with_headers=False):
        """Create a lightweight tag; a Reply, with status, header lines and body when `with_headers`."""
        raise NotImplementedError

    def create_annotated_tag(self, tag, sha):
        """Create a tag object and the tag that points at it; a Reply whose `error` names the step that failed."""
        raise NotImplementedError

    def create_prerelease(self, tag, sha, title, notes):
        """Publish a pre-release at `sha`, which creates the tag; a Reply."""
        raise NotImplementedError

    def get_branch(self, name):
        """The branch `name` with its tip: `commit` holds `sha`, `parents` and `commit` (message, committer)."""
        raise NotImplementedError

    def branch_names(self):
        """The names of all branches."""
        raise NotImplementedError

    def list_artifacts(self):
        """The stored artifacts of all CI workflow runs."""
        raise NotImplementedError

    def delete_artifact(self, artifact_id):
        raise NotImplementedError

    def delete_run(self, run_id):
        """Delete the record of one CI workflow run."""
        raise NotImplementedError

    def delete_run_logs(self, run_id):
        raise NotImplementedError


    def list_labels(self):
        """The labels of the repository, as dicts with `name`."""
        raise NotImplementedError

    def create_label(self, name, color):
        """Create a label; one that exists already is no error."""
        raise NotImplementedError

    def delete_label(self, name):
        raise NotImplementedError

    def reopen_issue(self, number):
        raise NotImplementedError


    def commit_prs(self, sha):
        """The PRs that contain the commit `sha`."""
        raise NotImplementedError

    def pr_body_edited_at(self, number):
        """When the body of PR `number` was last edited, or None for never; raises when it cannot be told."""
        raise NotImplementedError
