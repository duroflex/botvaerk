"""In-memory Forge for offline tests. Seed the dicts, call the code under test, inspect `writes`."""
from botvaerk_forge.base import Forge, ForgeError


class FakeForge(Forge):
    def __init__(self, prs=None, issues=None, comments=None, files=None, commits=None, runs=None,
                 jobs=None, compares=None, default="main", repo="o/r"):
        self.repo = repo
        self.default = default
        self.jobs = dict(jobs or {})          # run id -> [job]
        self.compares = dict(compares or {})  # (base, head) -> compare dict
        self.prs = dict(prs or {})            # number -> PR dict
        self.issues = dict(issues or {})      # number -> issue dict
        self.comments = {k: list(v) for k, v in (comments or {}).items()}   # number -> [comment]
        self.files = dict(files or {})        # PR number -> [file]
        self.commits = dict(commits or {})    # sha -> commit
        self.runs = dict(runs or {})          # sha -> [run]
        self.writes = []                      # (kind, args...) in call order
        self.reads = []                       # (kind, args...) of the reads a module pays for, in call order

    @staticmethod
    def _need(table, key, what):
        if key not in table:
            raise ForgeError(404, "Not Found", f"{what} {key}")
        return table[key]

    def get_pr(self, number):
        self.reads.append(("get_pr", number))
        return self._need(self.prs, number, "pr")

    def list_prs(self, state="open", base=None, head=None):
        self.reads.append(("list_prs", state))
        return [p for p in self.prs.values()
                if (state == "all" or p.get("state", "open") == state)
                and (not base or p.get("base", {}).get("ref") == base)
                and (not head or p.get("head", {}).get("ref") == head.split(":")[-1])]

    def pr_files(self, number):
        self.reads.append(("pr_files", number))
        return self.files.get(number, [])

    def get_issue(self, number):
        self.reads.append(("get_issue", number))
        return self._need(self.issues, number, "issue")

    def list_comments(self, number):
        self.reads.append(("list_comments", number))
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
        self.reads.append(("get_commit", sha))
        return self._need(self.commits, sha, "commit")

    def check_runs(self, sha):
        self.reads.append(("check_runs", sha))
        return self.runs.get(sha, [])

    def default_branch(self):
        self.reads.append(("default_branch",))
        return self.default

    def compare(self, base, head):
        self.reads.append(("compare", base, head))
        return self._need(self.compares, (base, head), "compare")

    def list_issues(self, state="open", label=None):
        self.reads.append(("list_issues", state, label))
        return [i for i in self.issues.values()
                if (state == "all" or i.get("state", "open") == state)
                and (not label or label in {l.get("name") for l in i.get("labels", [])})]

    def run_jobs(self, run_id):
        self.reads.append(("run_jobs", run_id))
        return self.jobs.get(run_id, [])

    def remove_label(self, number, label):
        self.writes.append(("remove_label", number, label))

    def close_issue(self, number, reason="completed"):
        self.writes.append(("close_issue", number, reason))
        if number in self.issues:
            self.issues[number]["state"] = "closed"

    def merge_pr(self, number, method, sha):
        self.writes.append(("merge_pr", number, method, sha))
        return {"merged": True, "sha": sha}

    def dispatch_workflow(self, workflow, ref):
        self.writes.append(("dispatch_workflow", workflow, ref))
