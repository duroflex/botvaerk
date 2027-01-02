"""In-memory Forge for offline tests. Seed the dicts, call the code under test, inspect `writes`."""
from botvaerk_forge.base import Forge, ForgeError


class FakeForge(Forge):
    def __init__(self, prs=None, issues=None, comments=None, files=None, commits=None, runs=None,
                 jobs=None, compares=None, default="main", repo="o/r", branches=None, texts=None, trees=None,
                 dry_run=False, reach=None, events=None, commit_checks=None, timelines=None, parents=None,
                 pr_commits=None, blobs=None, required=None, raw=None,
                 statuses=None, main_commits=None, artifacts=(), labels=(), branch_info=(), prs_of_commit=(), edited=()):
        self.artifacts, self.labels = list(artifacts), list(labels)  # labels: names
        # by name, commit sha and PR number: the branch, its PRs, the time the body was last edited
        self.branch_info, self.prs_of_commit, self.edited = dict(branch_info), dict(prs_of_commit), dict(edited)
        self.timelines = dict(timelines or {})  # number -> [timeline item]
        self.parents = dict(parents or {})      # number -> parent issue dict
        self.commit_lists = dict(pr_commits or {})  # number -> [commit]
        self.blobs = dict(blobs or {})          # sha -> bytes
        self.required = dict(required or {})    # branch -> [check name]
        self.statuses = dict(statuses or {})    # ref -> [commit status]
        self.main_commits = dict(main_commits or {})  # branch -> [commit]
        self.raw = dict(raw or {})              # path -> answer of raw_get
        self.repo = repo
        self.dry_run = dry_run
        self.branches = dict(branches or {})  # name -> tip sha
        self.texts = dict(texts or {})        # (path, ref) -> file text
        self.trees = dict(trees or {})        # sha -> tree dict
        self.default = default
        self.reach = dict(reach or {})        # (repo, branch, sha) -> bool; missing = unknown
        self.jobs = dict(jobs or {})          # run id -> [job]
        self.compares = dict(compares or {})  # (base, head) -> compare dict
        self.prs = dict(prs or {})            # number -> PR dict
        self.issues = dict(issues or {})      # number -> issue dict
        self.comments = {k: list(v) for k, v in (comments or {}).items()}   # number -> [comment]
        self.files = dict(files or {})        # PR number -> [file]
        self.commits = dict(commits or {})    # sha -> commit
        self.runs = dict(runs or {})          # sha -> [run]
        self.events = dict(events or {})      # number -> [issue event]
        self.commit_checks = dict(commit_checks or {})  # sha -> [check run]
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
        self.reads.append(("list_prs", state, base, head))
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

    def commit_check_runs(self, sha, first_page_only=False):
        self.reads.append(("commit_check_runs", sha))
        return self.commit_checks.get(sha, [])

    private = False

    def is_private(self):
        self.reads.append(("is_private",))
        return self.private

    def default_branch(self):
        self.reads.append(("default_branch",))
        return self.default

    def reachable_from(self, repo, branch, sha):
        self.reads.append(("reachable_from", repo, branch, sha))
        return self.reach.get((repo, branch, sha))

    def compare(self, base, head, counts_only=False):
        self.reads.append(("compare", base, head))
        return self._need(self.compares, (base, head), "compare")

    def pr_url(self, number):
        return f"https://github.com/{self.repo}/pull/{number}"

    def repo_comments(self):
        self.reads.append(("repo_comments",))
        return [{"issue_url": f"{self.repo}/issues/{n}", **c} for n, cs in self.comments.items() for c in cs]

    queued = (None, [])   # (count, runs) of queued_runs

    def queued_runs(self):
        self.reads.append(("queued_runs",))
        return self.queued

    history = {}      # workflow file -> [run], newest first
    logs = {}         # job id -> log text
    run_total = merged_total = 0

    def workflow_runs(self, workflow, limit):
        self.reads.append(("workflow_runs", workflow, limit))
        return self.history.get(workflow, [])[:limit]

    def job_log(self, job_id):
        self.reads.append(("job_log", job_id))
        return self._need(self.logs, job_id, "job log")

    def count_runs(self):
        return self.run_total

    def count_merged_prs(self):
        return self.merged_total

    def list_issues(self, state="open", label=None, since=None):
        self.reads.append(("list_issues", state, label))
        return [i for i in self.issues.values()
                if (state == "all" or i.get("state", "open") == state)
                and (not label or label in {l.get("name") for l in i.get("labels", [])})
                and (not since or (i.get("updated_at") or since) >= since)]

    def run_jobs(self, run_id):
        self.reads.append(("run_jobs", run_id))
        return self.jobs.get(run_id, [])

    def issue_events(self, number):
        self.reads.append(("issue_events", number))
        return list(self.events.get(number, []))

    def remove_label(self, number, label):
        self.writes.append(("remove_label", number, label))

    def close_issue(self, number, reason="completed"):
        self.writes.append(("close_issue", number, reason))
        if number in self.issues:
            self.issues[number]["state"] = "closed"

    def merge_pr(self, number, method, sha):
        self.writes.append(("merge_pr", number, method, sha))
        return {"merged": True, "sha": sha}

    def dispatch_workflow(self, workflow, ref, inputs=None):
        self.writes.append(("dispatch_workflow", workflow, ref) + ((dict(inputs),) if inputs else ()))

    def branch_sha(self, branch):
        self.reads.append(("branch_sha", branch))
        return self._need(self.branches, branch, "branch")

    def create_branch(self, name, sha):
        self.branches[name] = sha
        self.writes.append(("create_branch", name, sha))

    def delete_branch(self, name):
        self.branches.pop(name, None)
        self.writes.append(("delete_branch", name))

    def list_branches(self, prefix):
        self.reads.append(("list_branches", prefix))
        return [n for n in self.branches if n.startswith(prefix)]

    def move_branch(self, branch, sha, force=False):
        self.branches[branch] = sha
        self.writes.append(("move_branch", branch, sha, force))

    def merge_branch(self, base, head, message):
        self.writes.append(("merge_branch", base, head, message))
        return {"sha": f"merge{len(self.writes)}"}

    def update_pr_branch(self, number, expected_sha):
        self.writes.append(("update_pr_branch", number, expected_sha))

    def convert_to_draft(self, pr):
        self.writes.append(("convert_to_draft", pr["number"]))
        if pr["number"] in self.prs:
            self.prs[pr["number"]]["draft"] = True

    def close_pr(self, number):
        self.writes.append(("close_pr", number))
        if number in self.prs:
            self.prs[number]["state"] = "closed"

    def create_issue(self, title, body, labels=None):
        number = 1 + max(self.issues, default=0)
        self.issues[number] = {"number": number, "title": title, "body": body,
                               "labels": [{"name": n} for n in labels or ()]}
        self.writes.append(("create_issue", title, body, list(labels or ())))
        return self.issues[number]

    def file_text(self, path, ref=None):
        self.reads.append(("file_text", path, ref))
        return self.texts.get((path, ref))

    def get_tree(self, sha):
        self.reads.append(("get_tree", sha))
        return self._need(self.trees, sha, "tree")

    def create_tree(self, base_tree, entries):
        self.writes.append(("create_tree", base_tree, list(entries)))
        return {"sha": f"tree{len(self.writes)}"}

    def create_commit(self, message, tree, parents):
        self.writes.append(("create_commit", message, tree, list(parents)))
        return {"sha": f"commit{len(self.writes)}"}

    def rerun_failed_jobs(self, run_id):
        self.writes.append(("rerun_failed_jobs", run_id))

    def list_runs(self, status, created=None):
        self.reads.append(("list_runs", status))
        return [r for runs in self.runs.values() for r in runs if r.get("status") == status
                and (not created or str(created[0]) <= r.get("created_at", "")[:10] <= str(created[1]))]

    def get_run(self, run_id):
        self.reads.append(("get_run", run_id))
        return self._need({r["id"]: r for runs in self.runs.values() for r in runs}, run_id, "run")

    def cancel_run(self, run_id):
        self.writes.append(("cancel_run", run_id))

    def rerun_run(self, run_id):
        self.writes.append(("rerun_run", run_id))

    def for_repo(self, repo):
        self.reads.append(("for_repo", repo))
        return self

    def raw_get(self, path):
        self.reads.append(("raw_get", path))
        return self._need(self.raw, path, "path")

    def required_status_checks(self, branch):
        self.reads.append(("required_status_checks", branch))
        return sorted(self.required.get(branch, []))

    def issue_timeline(self, number):
        self.reads.append(("issue_timeline", number))
        return list(self.timelines.get(number, []))

    def parent_issue(self, number):
        self.reads.append(("parent_issue", number))
        return self._need(self.parents, number, "parent of")

    def pr_commits(self, number):
        self.reads.append(("pr_commits", number))
        return list(self.commit_lists.get(number, []))

    def pr_commit_shas(self, number):
        return [c["sha"] for c in self.pr_commits(number)]

    def merge_base(self, base, head):
        return self.compare(base, head)["merge_base_commit"]["sha"]

    def compare_full(self, base, head):
        d = self.compare(base, head)
        return (d.get("commits", []), d.get("files", []), d.get("status"),
                (d.get("base_commit") or {}).get("sha"), (d.get("merge_base_commit") or {}).get("sha"))

    def compare_files(self, base, head):
        return self.compare(base, head).get("files", [])

    def branch_commit(self, branch):
        return self.branch_sha(branch)

    def blob(self, sha):
        self.reads.append(("blob", sha))
        return self._need(self.blobs, sha, "blob")

    def file_content(self, path, ref):
        return self.file_text(path, ref)

    def recent_closed_prs(self, stop=None, max_pages=None):
        self.reads.append(("recent_closed_prs",))
        return sorted((p for p in self.prs.values() if p.get("state", "closed") == "closed"),
                      key=lambda p: p.get("updated_at") or "", reverse=True)

    def branch_commits(self, branch, since, until):
        self.reads.append(("branch_commits", branch, since, until))
        return list(self.main_commits.get(branch, []))

    def commit_statuses(self, ref):
        self.reads.append(("commit_statuses", ref))
        return list(self.statuses.get(ref, []))

    def _records(kind):
        return lambda self, *args: self.writes.append((kind, *args))

    def _reads(kind, answer):
        return lambda self, *args: self.reads.append((kind, *args)) or answer(self, *args)

    def create_label(self, name, color, description=""):   # the description is not recorded
        self.writes.append(("create_label", name, color))

    delete_artifact, delete_run, delete_run_logs = map(_records, ("delete_artifact", "delete_run", "delete_run_logs"))
    delete_label, reopen_issue = map(_records, ("delete_label", "reopen_issue"))
    get_branch = _reads("get_branch", lambda self, name: self._need(self.branch_info, name, "branch"))
    branch_names = _reads("branch_names", lambda self: list(self.branches))
    list_artifacts = _reads("list_artifacts", lambda self: list(self.artifacts))
    list_labels = _reads("list_labels", lambda self: [{"name": n} for n in self.labels])
    commit_prs = _reads("commit_prs", lambda self, sha: list(self.prs_of_commit.get(sha, [])))
    pr_body_edited_at = _reads("pr_body_edited_at", lambda self, number: self.edited.get(number))
