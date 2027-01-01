"""A forge over path-style fakes: `pages(path)` gives a whole list, `get(path)` one value (the flow tests read better so)."""
from botvaerk_forge.base import Forge


class PathForge(Forge):
    def __init__(self, pages, get=lambda path: {}, repo="o/r", on_comment=None, text=None):
        self.pages, self.get, self.repo, self.on_comment, self.text = pages, get, repo, on_comment, text

    def list_issues(self, state="open", label=None, since=None):
        return self.pages(f"issues?state={state}" + (f"&since={since}" if since else ""))

    def list_prs(self, state="open", base=None, head=None):
        return self.pages(f"pulls?state={state}")

    def recent_closed_prs(self, stop=None, max_pages=None):
        return self.pages("pulls?state=closed")

    def get_pr(self, number):
        return self.get(f"pulls/{number}")

    def pr_files(self, number):
        return self.pages(f"pulls/{number}/files")

    def pr_commits(self, number):
        return self.pages(f"pulls/{number}/commits")

    def issue_events(self, number):
        return self.pages(f"issues/{number}/events")

    def list_comments(self, number):
        return self.pages(f"issues/{number}/comments")

    def repo_comments(self):
        return self.pages("issues/comments")

    def add_comment(self, number, body):
        return self.on_comment(number, body)

    def commit_check_runs(self, sha, first_page_only=False):
        return (self.get(f"commits/{sha}/check-runs") or {}).get("check_runs") or []

    def queued_runs(self):
        answer = self.get("actions/runs?status=queued") or {}
        return answer.get("total_count"), answer.get("workflow_runs") or []

    def file_text(self, path, ref=None):
        return self.text
