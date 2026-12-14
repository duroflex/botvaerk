"""In-memory Forge for offline tests. Seed the dicts, call the code under test, inspect `writes`."""
from botvaerk_forge.base import Forge, ForgeError


class FakeForge(Forge):
    def __init__(self, prs=None, issues=None, comments=None, files=None, commits=None, runs=None):
        self.prs = dict(prs or {})            # number -> PR dict
        self.issues = dict(issues or {})      # number -> issue dict
        self.comments = {k: list(v) for k, v in (comments or {}).items()}   # number -> [comment]
        self.files = dict(files or {})        # PR number -> [file]
        self.commits = dict(commits or {})    # sha -> commit
        self.runs = dict(runs or {})          # sha -> [run]
        self.writes = []                      # (kind, args...) in call order

    @staticmethod
    def _need(table, key, what):
        if key not in table:
            raise ForgeError(404, "Not Found", f"{what} {key}")
        return table[key]

    def get_pr(self, number):
        return self._need(self.prs, number, "pr")

    def list_prs(self, state="open", base=None, head=None):
        return [p for p in self.prs.values()
                if (state == "all" or p.get("state", "open") == state)
                and (not base or p.get("base", {}).get("ref") == base)
                and (not head or p.get("head", {}).get("ref") == head.split(":")[-1])]

    def pr_files(self, number):
        return self.files.get(number, [])

    def get_issue(self, number):
        return self._need(self.issues, number, "issue")

    def list_comments(self, number):
        return list(self.comments.get(number, []))

    def add_comment(self, number, body):
        c = {"id": 1 + sum(len(v) for v in self.comments.values()), "body": body}
        self.comments.setdefault(number, []).append(c)
        self.writes.append(("add_comment", number, body))
        return c

    def update_comment(self, comment_id, body):
        for cs in self.comments.values():
            for c in cs:
                if c["id"] == comment_id:
                    c["body"] = body
                    self.writes.append(("update_comment", comment_id, body))
                    return c
        raise ForgeError(404, "Not Found", f"comment {comment_id}")

    def add_labels(self, number, labels):
        self.writes.append(("add_labels", number, list(labels)))
        return [{"name": n} for n in labels]

    def get_commit(self, sha):
        return self._need(self.commits, sha, "commit")

    def check_runs(self, sha):
        return self.runs.get(sha, [])
