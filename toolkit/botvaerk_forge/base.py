"""The Forge interface: the calls Botvaerk makes on a code host. Add a method only when a module needs it."""


class ForgeError(Exception):
    """A forge call failed. `status` is the HTTP status (0 = no answer), `where` names the call."""

    def __init__(self, status, message="", where=""):
        super().__init__(f"{where}: HTTP {status}: {message}" if where else f"HTTP {status}: {message}")
        self.status = status
        self.message = message
        self.where = where


class Forge:
    repo = ""   # the repository this forge talks to, as "owner/name"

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

    def default_branch(self):
        """Name of the repository's default branch (read once, then cached)."""
        raise NotImplementedError

    def compare(self, base, head):
        """How `head` relates to `base`: a dict with `status` (identical|ahead|behind|diverged) and `ahead_by`."""
        raise NotImplementedError

    def list_issues(self, state="open", label=None):
        """Issues and PRs (a PR has a `pull_request` key), optionally only those carrying `label`."""
        raise NotImplementedError

    def run_jobs(self, run_id):
        """Jobs of one CI workflow run."""
        raise NotImplementedError

    def remove_label(self, number, label):
        raise NotImplementedError

    def close_issue(self, number, reason="completed"):
        raise NotImplementedError

    def merge_pr(self, number, method, sha):
        """Merge PR `number` with `method` (squash|merge); fails if its head is no longer `sha`."""
        raise NotImplementedError

    def dispatch_workflow(self, workflow, ref):
        """Start the workflow file `workflow` on branch `ref`."""
        raise NotImplementedError
