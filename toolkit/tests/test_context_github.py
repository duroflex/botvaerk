import base64
import json
import unittest

from botvaerk_checks.context import load
from botvaerk_checks.context.fixture import FixtureContext
from botvaerk_checks.context.github import GhNotFound, GitHubContext
from tests.helpers import cli3

R = "o/n"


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
        f"repos/{R}/issues/5/comments": [{"user": {"login": "x"}, "body": "c", "created_at": "t", "html_url": "u1"}],
        f"repos/{R}/issues/7/comments": [{"user": {"login": "y"}, "body": "d", "created_at": "t", "html_url": "u2"}],
        f"repos/{R}/issues/5/events": [{"event": "labeled", "label": {"name": "gate:waived"}, "actor": {"login": "own"}},
                                       {"event": "closed"}],
        f"repos/{R}/issues/7/events": [],
        f"repos/{R}/pulls/5/files": [{"filename": "a.py"}, {"filename": "b.py"}],
        f"repos/{R}/commits/abc/check-runs": {"check_runs": [{"name": "ci", "status": "completed", "conclusion": "success"}]},
        f"repos/{R}/contents/.botvaerk/config.json?ref=abc": b64(json.dumps({"owner": "own"})),
        f"repos/{R}/contents/.botvaerk/profile.md?ref=abc": b64("# Hi\n- x\n"),
        f"repos/{R}/contents/f.txt?ref=abc": b64("hello"),
    }
    table.update(extra or {})

    def gh(path):
        if calls is not None:
            calls.append(path)
        base = path.split("?per_page=")[0] if "per_page=" in path else path
        if base not in table:
            raise GhNotFound(path)
        return table[base]
    return gh


class GitHubContextTest(unittest.TestCase):
    def ctx(self, **kw):
        calls = []
        return GitHubContext(R, 5, gh=fake(calls=calls, **kw)), calls

    def test_shapes(self):
        c, _ = self.ctx()
        self.assertEqual(c.pr, {"head_ref": "claude/feat-7-x", "base_ref": "main", "title": "T", "body": "",
                                "user": "bot", "additions": 3, "deletions": 1, "labels": ["a"]})
        self.assertEqual(c.issue, {"number": 7, "title": "I", "body": "b", "type": "Feature", "labels": ["l"],
                                   "assignees": ["u"], "parent": 2})
        self.assertEqual([x["user"] for x in c.comments], ["x", "y"])
        self.assertEqual(c.check_runs, [{"name": "ci", "status": "completed", "conclusion": "success"}])
        self.assertEqual(c.changed_files, ["a.py", "b.py"])
        self.assertEqual(c.diff_stat, {"additions": 3, "deletions": 1, "files": 2})
        self.assertEqual(c.label_events, [{"label": "gate:waived", "actor": "own", "action": "labeled"}])
        self.assertEqual(c.read("f.txt"), "hello")
        self.assertIsNone(c.read("nope"))
        self.assertEqual(c.config.owner, "own")
        self.assertEqual(c.profile.bullets("Hi"), ["x"])
        self.assertEqual(c.labels, ["a"])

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
        gh -= {"repo", "number"}
        lo -= {"cwd", "base"}
        self.assertEqual(fx, gh)
        self.assertEqual(fx, lo)


if __name__ == "__main__":
    unittest.main()
