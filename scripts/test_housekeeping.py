import io
import os
import re
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone

import housekeeping as hk

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
WF = open(os.path.join(ROOT, ".github", "workflows", "housekeeping.yml"), encoding="utf-8").read()
NOW = datetime(2026, 12, 12, tzinfo=timezone.utc)


def ago(days):
    return (NOW - timedelta(days=days)).isoformat()


def http_error(code):
    return urllib.error.HTTPError("u", code, "x", {}, None)


class FakeApi:
    """Reads come from the fields; writes are recorded unless dry_run, like Api."""
    repo, base = "o/r", "https://api.test"

    def __init__(self, dry_run=False, prs=(), runs=(), artifacts=(), issues=(), closed_prs=(), fail=()):
        self.dry_run, self.prs, self.runs, self.artifacts = dry_run, list(prs), list(runs), list(artifacts)
        self.issues, self.closed_prs, self.fail = list(issues), {p["number"]: p for p in closed_prs}, dict(fail)
        self.writes = []

    def paginate(self, path, key=None):
        if path == "pulls?state=open":
            return self.prs
        if path.startswith("actions/runs?status=completed&created=<"):
            return self.runs
        if path.startswith("actions/runs?status="):
            return [r for r in self.runs if r.get("status") == path.split("=")[1] or r.get("conclusion") == path.split("=")[1]]
        if path == "actions/artifacts":
            return self.artifacts
        return self.issues

    def get(self, path):
        return self.closed_prs[int(path.split("/")[1])]

    def _write(self, method, path, data=None):
        if path in self.fail:
            raise http_error(self.fail[path])
        if not self.dry_run:
            self.writes.append((method, path, data))

    post = lambda self, path, data=None: self._write("POST", path, data)  # noqa: E731
    patch = lambda self, path, data=None: self._write("PATCH", path, data)  # noqa: E731
    delete = lambda self, path: self._write("DELETE", path)  # noqa: E731


def pr(number, ref="b", sha="s", user="human", draft=False, updated=0, repo="o/r"):
    return {"number": number, "title": f"PR {number}", "user": {"login": user}, "head": {"ref": ref, "sha": sha, "repo": {"full_name": repo}},
            "draft": draft, "updated_at": ago(updated)}


def run(id, sha="x", branch="b", age=40, status="completed", conclusion="success", prs=()):
    return {"id": id, "head_sha": sha, "head_branch": branch, "created_at": ago(age), "status": status, "conclusion": conclusion,
            "pull_requests": [{"number": n} for n in prs]}


def artifact(id, run_id, expired=False):
    return {"id": id, "expired": expired, "workflow_run": {"id": run_id}}


def issue(number, labels=("stage:build",), updated=10, title="An issue", **kw):
    return {"number": number, "title": title, "labels": [{"name": l} for l in labels], "updated_at": ago(updated), "body": "", **kw}


def go(api, retention=30, stale=7):
    out = io.StringIO()
    work = hk.Housekeeping(api, retention, stale, now=NOW, out=out)
    errors = work.run()
    return work, errors, out.getvalue()


def deletes(api):
    return [p for m, p, _ in api.writes if m == "DELETE"]


class Parked(unittest.TestCase):
    def test_bot_pr_runs_are_deleted_whatever_their_age(self):
        api = FakeApi(prs=[pr(5, "batch/1", user=hk.BOT)], runs=[
            run(1, branch="batch/1", age=0, status="completed", conclusion="action_required"),
            run(2, branch="batch/1", age=0, status="action_required", conclusion=None)])
        _, errors, out = go(api)
        self.assertEqual((errors, deletes(api)), (0, ["actions/runs/1", "actions/runs/2"]))
        self.assertIn("deleted run 1 (parked on bot PR #5)", out)

    def test_human_pr_and_other_runs_are_never_touched(self):
        api = FakeApi(prs=[pr(5, "feat", user="dad")], runs=[
            run(1, branch="feat", age=0, conclusion="action_required"),
            run(2, branch="batch/1", age=0, conclusion="failure")])
        self.assertEqual(deletes(go(api)[0].api), [])

    def test_fork_pr_with_the_same_branch_name_is_not_a_bot_pr(self):
        api = FakeApi(prs=[pr(5, "batch/1", user=hk.BOT, repo="fork/r")], runs=[run(1, branch="batch/1", age=0, conclusion="action_required")])
        self.assertEqual(go(api)[0].counts["runs"], 0)

    def test_closed_pr_run_needs_to_be_older_than_a_day(self):
        closed = {"number": 9, "state": "closed"}
        api = FakeApi(runs=[run(1, age=2, conclusion="action_required", prs=[9]), run(2, age=0, conclusion="action_required", prs=[9])],
                      closed_prs=[closed])
        self.assertEqual(deletes(go(api)[0].api), ["actions/runs/1"])

    def test_open_pr_run_that_is_not_a_bot_pr_stays(self):
        api = FakeApi(runs=[run(1, age=2, conclusion="action_required", prs=[9])], closed_prs=[{"number": 9, "state": "open"}])
        self.assertEqual(deletes(go(api)[0].api), [])


class Expiry(unittest.TestCase):
    def test_old_completed_runs_lose_logs_and_artifacts_but_keep_the_record(self):
        api = FakeApi(runs=[run(1, age=40), run(2, age=40)], artifacts=[artifact(7, 1), artifact(8, 1), artifact(9, 1, expired=True), artifact(10, 3)])
        _, errors, out = go(api)
        self.assertEqual(deletes(api), ["actions/runs/1/logs", "actions/artifacts/7", "actions/artifacts/8", "actions/runs/2/logs"])
        self.assertIn("deleted artifacts 2 of run 1", out)
        self.assertIn("deleted logs of run 1", out)

    def test_runs_inside_the_retention_and_open_pr_heads_stay(self):
        api = FakeApi(prs=[pr(5, sha="live")], runs=[run(1, age=10), run(2, sha="live", age=40)], artifacts=[artifact(7, 2)])
        self.assertEqual(deletes(go(api)[0].api), [])

    def test_a_run_deleted_as_parked_is_not_expired_again(self):
        api = FakeApi(prs=[pr(5, "batch/1", user=hk.BOT)],
                      runs=[run(1, branch="batch/1", age=40, conclusion="action_required")])
        self.assertEqual(deletes(go(api)[0].api), ["actions/runs/1"])

    def test_logs_already_gone_are_not_an_error(self):
        api = FakeApi(runs=[run(1, age=40)], fail={"actions/runs/1/logs": 404})
        work, errors, out = go(api)
        self.assertEqual((errors, work.counts["run logs"]), (0, 0))

    def test_cap(self):
        api = FakeApi(runs=[run(i, age=40) for i in range(1, hk.MAX_DELETIONS + 50)])
        work, _, out = go(api)
        self.assertEqual(len(deletes(api)), hk.MAX_DELETIONS)
        self.assertIn(f"stopped at the cap of {hk.MAX_DELETIONS} deletions", out)

    def test_retention_below_seven_days_is_refused(self):
        for value in ("6", "x", "-1"):
            env = {"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t", "RETENTION_DAYS": value}
            self.assertEqual(hk.main(env, io.StringIO()), 2)
        self.assertEqual(hk.main({"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t", "STALE_DAYS": "0"}, io.StringIO()), 2)


class Errors(unittest.TestCase):
    def test_one_failing_item_does_not_stop_the_rest(self):
        api = FakeApi(runs=[run(1, age=40), run(2, age=40)], fail={"actions/runs/1/logs": 500})
        work, errors, out = go(api)
        self.assertEqual(errors, 1)
        self.assertIn("error logs of run 1", out)
        self.assertEqual(deletes(api), ["actions/runs/2/logs"])

    def test_without_the_open_prs_nothing_is_deleted(self):
        class NoPrs(FakeApi):
            def paginate(self, path, key=None):
                if path == "pulls?state=open":
                    raise http_error(500)
                return super().paginate(path, key)
        api = NoPrs(runs=[run(1, age=40)])
        self.assertEqual((go(api)[1], deletes(api)), (1, []))

    def test_main_exit_code(self):
        self.assertEqual(hk.main({}, io.StringIO()), 2)


class Flagging(unittest.TestCase):
    def tracking(self, body="old"):
        return issue(3, ("cleanup",), 1, hk.TITLE, body=body)

    def test_stale_stage_issues_and_draft_prs_are_listed_in_a_new_issue(self):
        api = FakeApi(prs=[pr(5, draft=True, updated=9), pr(6, draft=True, updated=1), pr(7, draft=False, updated=9)],
                      issues=[issue(1, updated=9, title="Fix `x` @dad #4"), issue(2, ("bug",), 30), issue(4, updated=1), issue(8, updated=30, pull_request={})])
        work, errors, _ = go(api)
        method, path, data = [w for w in api.writes if w[1] == "issues"][0]
        self.assertEqual(data["title"], hk.TITLE)
        self.assertEqual(data["labels"], ["cleanup"])
        lines = data["body"].split("\n\n", 1)[1].split("\n")
        self.assertEqual(len(lines), 2)
        self.assertIn("issue #1 Fix 'x' @​dad #​4 (stage:build): no update for 9 days", lines[0])
        self.assertIn("draft PR #5", lines[1])
        self.assertEqual(deletes(api), [])

    def test_existing_issue_is_rewritten_and_never_duplicated(self):
        api = FakeApi(issues=[issue(1, updated=9), self.tracking()])
        go(api)
        self.assertEqual([w[:2] for w in api.writes], [("PATCH", "issues/3")])

    def test_issue_is_closed_with_a_comment_when_nothing_is_stale(self):
        api = FakeApi(issues=[self.tracking()])
        go(api)
        self.assertEqual([w[:2] for w in api.writes], [("POST", "issues/3/comments"), ("PATCH", "issues/3")])
        self.assertEqual(api.writes[1][2], {"state": "closed"})

    def test_nothing_stale_and_no_issue_writes_nothing(self):
        api = FakeApi(issues=[issue(1, updated=1)])
        self.assertEqual(go(api)[0].api.writes, [])

    def test_long_lists_are_cut(self):
        api = FakeApi(issues=[issue(i, updated=9) for i in range(1, hk.MAX_LISTED + 4)])
        go(api)
        body = [w for w in api.writes if w[1] == "issues"][0][2]["body"]
        self.assertIn("... 3 more, see the workflow log", body)


class DryRun(unittest.TestCase):
    def test_dry_run_prints_would_and_writes_nothing(self):
        api = FakeApi(dry_run=True, prs=[pr(5, "batch/1", user=hk.BOT)], runs=[run(1, branch="batch/1", age=0, conclusion="action_required"), run(2, age=40)],
                      artifacts=[artifact(7, 2)], issues=[issue(1, updated=9)])
        work, errors, out = go(api)
        self.assertEqual((api.writes, errors), ([], 0))
        for line in ("would delete run 1 (parked on bot PR #5)", "would delete logs of run 2", "would delete artifacts 1 of run 2", "would open issue"):
            self.assertIn(line, out)
        self.assertNotIn("deleted run", out)
        self.assertRegex(out, r"# summary: 1 run\(s\), 1 run log\(s\) and 1 artifact\(s\) would be deleted, 1 stale item\(s\), 0 error\(s\)")


class Workflow(unittest.TestCase):
    def test_reusable_with_least_permissions(self):
        self.assertRegex(WF, r"\non:\n  workflow_call:\n")
        self.assertRegex(WF, r"\npermissions: \{\}\n")
        self.assertEqual(re.findall(r"^\s+([\w-]+): (?:read|write)$", WF, re.M), ["actions", "issues", "pull-requests", "contents"])

    def test_dry_run_default_and_defaults(self):
        self.assertRegex(WF, r"dry_run:\n(?:        .*\n)*?        default: true\n")
        self.assertIn('default: "30"', WF)
        self.assertIn('default: "7"', WF)

    def test_inputs_only_through_env_and_toolkit_only(self):
        self.assertNotIn("${{", "".join(re.findall(r"run: \|\n((?:          .*\n)+)", WF)))
        self.assertEqual(WF.count("actions/checkout@"), 1)
        self.assertEqual(WF.count("persist-credentials: false"), 1)
        self.assertEqual(WF.count("github.token"), 1)
        self.assertEqual(WF.count("ref: ${{ job.workflow_sha }}"), 1)
        self.assertTrue(WF.rstrip().endswith("python3 -I botvaerk/scripts/housekeeping.py"))


if __name__ == "__main__":
    unittest.main()
