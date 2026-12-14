"""The Forge interface: the calls Botvaerk makes on a code host. Add a method only when a module needs it."""


class ForgeError(Exception):
    """A forge call failed. `status` is the HTTP status (0 = no answer), `where` names the call."""

    def __init__(self, status, message="", where=""):
        super().__init__(f"{where}: HTTP {status}: {message}" if where else f"HTTP {status}: {message}")
        self.status = status
        self.message = message
        self.where = where


class Forge:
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
