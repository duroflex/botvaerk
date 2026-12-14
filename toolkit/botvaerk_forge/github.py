"""GitHub adapter of the Forge interface. The only place that knows GitHub REST paths."""
from botvaerk_forge.base import Forge, ForgeError
from botvaerk_gate.gh_rest import ApiError, GhApi


class GitHubForge(Forge):
    def __init__(self, repo=None, api=None):
        """`api` is a GhApi-like object (request/get/paged); tests inject a fake, nothing else touches the network."""
        self.api = api or GhApi(repo)

    def _call(self, fn, *args):
        try:
            return fn(*args)
        except ApiError as e:
            raise ForgeError(e.status, e.message, e.where) from None

    def get_pr(self, number):
        return self._call(self.api.get, f"/repos/{{repo}}/pulls/{int(number)}")

    def list_prs(self, state="open", base=None, head=None):
        q = f"state={state}" + (f"&base={base}" if base else "") + (f"&head={head}" if head else "")
        return self._call(self.api.paged, f"/repos/{{repo}}/pulls?{q}")

    def pr_files(self, number):
        return self._call(self.api.paged, f"/repos/{{repo}}/pulls/{int(number)}/files")

    def get_issue(self, number):
        return self._call(self.api.get, f"/repos/{{repo}}/issues/{int(number)}")

    def list_comments(self, number):
        return self._call(self.api.paged, f"/repos/{{repo}}/issues/{int(number)}/comments")

    def add_comment(self, number, body):
        return self._call(self.api.request, "POST", f"/repos/{{repo}}/issues/{int(number)}/comments", {"body": body})

    def update_comment(self, comment_id, body):
        return self._call(self.api.request, "PATCH", f"/repos/{{repo}}/issues/comments/{int(comment_id)}",
                          {"body": body})

    def add_labels(self, number, labels):
        return self._call(self.api.request, "POST", f"/repos/{{repo}}/issues/{int(number)}/labels",
                          {"labels": list(labels)})

    def get_commit(self, sha):
        return self._call(self.api.get, f"/repos/{{repo}}/commits/{sha}")

    def check_runs(self, sha):
        return self._call(self.api.paged, f"/repos/{{repo}}/actions/runs?head_sha={sha}", "workflow_runs")
