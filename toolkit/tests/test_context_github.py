import base64
import json
import unittest
from unittest import mock

from botvaerk_checks.context import load
from botvaerk_checks.context.fixture import FixtureContext
from botvaerk_checks.context.github import GhError, GhNotFound, GitHubContext, gh_json
from botvaerk_forge import GitHubForge
from botvaerk_forge.client import GhApi
from tests.helpers import cli3

R = "o/n"
RUN = {"id": 1, "name": "ci", "status": "completed", "conclusion": "success", "started_at": "s",
       "completed_at": "e", "check_suite": {"id": 2}, "details_url": "d", "app": {"slug": "gh"}}


def fake(extra=None, calls=None):
    def b64(s):
        return {"encoding": "base64", "content": base64.b64encode(s.encode()).decode()}
    table = {
        f"repos/{R}/pulls/5": {
            "head": {"ref": "claude/feat-7-x", "sha": "abc"}, "base": {"ref": "main"}, "title": "T", "body": None,
            "user": {"login": "bot"}, "additions": 3, "deletions": 1, "changed_files": 2, "labels": [{"name": "a"}]},
        f"repos/{R}/issues/7": {"number": 7, "title": "I", "body": "b", "type": {"name": "Feature"},
                                "labels": [{"name": "l"}], "assignees": [{"login": "u"}],
                                "parent_issue_url": f"https://api.github.com/repos/{R}/issues/2"},
        f"repos/{R}/issues/5/comments": [{"user": {"login": "x"}, "author_association": "OWNER", "body": "c", "created_at": "t", "html_url": "u1"}],
        f"repos/{R}/issues/7/comments": [{"user": {"login": "y"}, "body": "d", "created_at": "t", "html_url": "u2"}],
        f"repos/{R}/issues/5/events": [{"event": "labeled", "label": {"name": "gate:waived"}, "actor": {"login": "own"}},
                                       {"event": "closed"}],
        f"repos/{R}/issues/7/events": [],
        f"repos/{R}/pulls/5/commits": [{"sha": "c1", "commit": {"author": {"date": "2026-12-01T10:00:00Z"}}}],
        f"repos/{R}/pulls/5/files": [{"filename": "a.py"}, {"filename": "b.py"}],
        f"repos/{R}/commits/abc/check-runs": {"check_runs": [RUN]},
        f"repos/{R}/actions/runs?head_sha=abc": {"workflow_runs": [{"id": 9, "workflow_id": 1, "check_suite_id": 3}]},
        f"repos/{R}/contents/.botvaerk/config.json?ref=abc": b64(json.dumps({"owner": "own"})),
        f"repos/{R}/contents/.botvaerk/profile.md?ref=abc": b64("# Hi\n- x\n"),
        f"repos/{R}/contents/f.txt?ref=abc": b64("hello"),
    }
    table.update(extra or {})

    def gh(path):
        if calls is not None:
            calls.append(path)
        base = path.split("&per_page=")[0].split("?per_page=")[0]
        if base not in table:
            raise GhNotFound(path)
        return table[base]
    return gh


class GitHubContextTest(unittest.TestCase):
    def test_file_changes_keep_the_diff(self):
        item = {"filename": "a.py", "status": "modified", "patch": "@@ -1 +1 @@\n+x", "additions": 1}
        c = GitHubContext(R, 5, gh=lambda path: [item])
        self.assertEqual(c.pr_file_changes, [{k: item[k] for k in ("filename", "status", "patch")}])

    def ctx(self, **kw):
        calls = []
        return GitHubContext(R, 5, gh=fake(calls=calls, **kw)), calls

    def test_shapes(self):
        c, _ = self.ctx()
        self.assertEqual(c.pr, {"head_ref": "claude/feat-7-x", "base_ref": "main", "title": "T", "body": "",
                                "user": "bot", "additions": 3, "deletions": 1, "labels": ["a"], "draft": False, "mergeable": None})
        self.assertEqual(c.issue, {"number": 7, "title": "I", "body": "b", "type": "Feature", "labels": ["l"],
                                   "assignees": ["u"], "parent": 2})
        self.assertEqual([x["user"] for x in c.comments], ["x", "y"])
        self.assertEqual(c.check_runs, [RUN])
        self.assertEqual(c.workflow_runs, [{"id": 9, "workflow_id": 1, "check_suite_id": 3}])
        self.assertEqual(c.changed_files, ["a.py", "b.py"])
        self.assertEqual(c.diff_stat, {"additions": 3, "deletions": 1, "files": 2,
                                         "per_file": {"a.py": {"additions": 0, "deletions": 0}, "b.py": {"additions": 0, "deletions": 0}}})
        self.assertEqual(c.label_events, [{"label": "gate:waived", "actor": "own", "action": "labeled", "number": 5}])
        self.assertEqual(c.commits, [{"sha": "c1", "author_date": "2026-12-01T10:00:00Z"}])
        self.assertEqual(c.read("f.txt"), "hello")
        self.assertIsNone(c.read("nope"))
        self.assertEqual(c.labels, ["a", "l"])

    def test_config_and_profile_are_defaults_not_head(self):
        c, calls = self.ctx()
        self.assertEqual(c.config.owner, "")
        self.assertFalse(c.config.waiver("any.thing"))
        self.assertEqual(c.profile.bullets("Hi"), [])
        self.assertFalse([p for p in calls if ".botvaerk" in p])

    def test_comments_keep_fields_and_source(self):
        c, _ = self.ctx()
        self.assertEqual(c.comments[0], {"user": "x", "author_association": "OWNER", "body": "c",
                                         "created_at": "t", "url": "u1", "source": "pr"})
        self.assertEqual([x["source"] for x in c.comments], ["pr", "issue"])

    def test_issue_from_body_closes_and_branch_wins(self):
        pr = fake()(f"repos/{R}/pulls/5")
        extra = {f"repos/{R}/issues/9": {"number": 9, "title": "N", "labels": [{"name": "z"}]},
                 f"repos/{R}/issues/9/comments": [], f"repos/{R}/issues/9/events": []}
        other = dict(pr, head={"ref": "feature/x", "sha": "abc"}, body="text\nfixes #9 and Closes #7")
        c = GitHubContext(R, 5, gh=fake({**extra, f"repos/{R}/pulls/5": other}))
        self.assertEqual(c.issue["number"], 9)
        self.assertEqual(c.labels, ["a", "z"])
        both = dict(pr, body="Resolves #9")
        c = GitHubContext(R, 5, gh=fake({**extra, f"repos/{R}/pulls/5": both}))
        self.assertEqual(c.issue["number"], 7)

    def test_lazy_single_call_for_pr(self):
        c, calls = self.ctx()
        c.pr
        self.assertEqual(len(calls), 1)
        c.pr
        self.assertEqual(len(calls), 1)

    def test_no_issue_for_other_branch(self):
        pr = fake()(f"repos/{R}/pulls/5")
        pr = dict(pr, head={"ref": "main", "sha": "abc"})
        c = GitHubContext(R, 5, gh=fake({f"repos/{R}/pulls/5": pr}))
        self.assertIsNone(c.issue)
        self.assertEqual([x["user"] for x in c.comments], ["x"])

    def test_pagination_loops_until_short_page(self):
        full = [{"filename": f"f{i}"} for i in range(100)]
        seen = []

        def gh(path):
            seen.append(path)
            if f"pulls/5/files" in path:
                return full if path.endswith("&page=1") else [{"filename": "last"}]
            return fake()(path)
        c = GitHubContext(R, 5, gh=gh)
        self.assertEqual(len(c.changed_files), 101)
        self.assertTrue(all("per_page=100" in p for p in seen if "files" in p))

    def test_gh_error_is_exit_2(self):
        from unittest import mock
        from botvaerk_checks.context.github import GhError
        with mock.patch("botvaerk_checks.context.github.gh_json", side_effect=GhError(0, "boom")):
            rc, _, err = cli3("run", "--event", "local", "--context", "github", "--repo", R, "--pr", "5")
        self.assertEqual(rc, 2)
        self.assertIn("boom", err)

    def test_usage_errors(self):
        for kw in ({"repo": "bad", "pr": 1}, {"repo": R, "pr": None}):
            with self.assertRaises(ValueError):
                load("github", **kw)
        rc, _, err = cli3("run", "--event", "pr", "--context", "github")
        self.assertEqual(rc, 2)


class ContractTest(unittest.TestCase):
    def test_same_attribute_names(self):
        from tests.test_context_local import make_local
        names = lambda o: {n for n in dir(o) if not n.startswith("_")} - {"from_file"}
        fx = names(FixtureContext())
        gh = names(GitHubContext(R, 5, gh=fake()))
        lo = names(make_local())
        gh -= {"number"}  # repo is on every context (None locally)
        lo -= {"cwd", "base"}
        self.assertEqual(fx, gh)
        self.assertEqual(fx, lo)


class GhJsonTest(unittest.TestCase):
    def test_raises_gh_errors(self):
        for err, kind in (("HTTP 404", GhNotFound), ("HTTP 500", GhError)):
            done = mock.Mock(returncode=1, stdout="", stderr=err)
            with mock.patch("botvaerk_checks.context.github.connect", lambda: GitHubForge(api=GhApi("o/r", run=lambda *a, **k: done))):
                with self.assertRaises(kind):
                    gh_json("repos/o/r")


if __name__ == "__main__":
    unittest.main()
