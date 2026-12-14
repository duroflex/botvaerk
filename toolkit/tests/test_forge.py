import json
import unittest
from unittest import mock

from botvaerk_forge import Forge, ForgeError, GitHubForge, HttpApi
from botvaerk_forge.fake import FakeForge
from botvaerk_gate.gh_rest import ApiError

from .fake_gh import FakeApi


def gh(api=None):
    api = api or FakeApi()
    return GitHubForge(api=api), api


class GitHubForgeTest(unittest.TestCase):
    def test_reads_hit_the_right_paths(self):
        f, api = gh(FakeApi().on("GET", "/repos/o/r/", lambda p, b: {"ok": p}))
        f.get_pr(7); f.pr_files(7); f.get_issue(3); f.list_comments(3); f.get_commit("abc"); f.check_runs("abc")
        f.list_prs(base="next", head="o:b")
        paths = [c[1] for c in api.calls]
        self.assertEqual(paths, [
            "/repos/o/r/pulls/7", "/repos/o/r/pulls/7/files", "/repos/o/r/issues/3",
            "/repos/o/r/issues/3/comments", "/repos/o/r/commits/abc", "/repos/o/r/actions/runs?head_sha=abc",
            "/repos/o/r/pulls?state=open&base=next&head=o:b"])

    def test_writes(self):
        f, api = gh(FakeApi().on("POST", "/repos/o/r/", {}).on("PATCH", "/repos/o/r/", {}))
        f.add_comment(3, "hi"); f.update_comment(9, "yo"); f.add_labels(3, ("a", "b"))
        self.assertEqual(api.writes(), [
            ("POST", "/repos/o/r/issues/3/comments", {"body": "hi"}),
            ("PATCH", "/repos/o/r/issues/comments/9", {"body": "yo"}),
            ("POST", "/repos/o/r/issues/3/labels", {"labels": ["a", "b"]})])

    def test_errors_become_forge_errors(self):
        f, _ = gh(FakeApi().on("GET", "/repos/o/r/pulls/1", ApiError(404, "gone", "GET x")))
        with self.assertRaises(ForgeError) as c:
            f.get_pr(1)
        self.assertEqual((c.exception.status, c.exception.where), (404, "GET x"))


class GitHubForgeMergeBotCallsTest(unittest.TestCase):
    def test_reads_hit_the_right_paths(self):
        f, api = gh(FakeApi().on("GET", "/repos/o/r", {"default_branch": "trunk"}))
        self.assertEqual(f.default_branch(), "trunk")
        f.compare("tr unk", "abc")
        f.list_issues()
        f.list_issues("open", "merge:ready")
        f.run_jobs(5)
        self.assertEqual([c[1] for c in api.calls], [
            "/repos/o/r", "/repos/o/r/compare/tr%20unk...abc", "/repos/o/r/issues?state=open",
            "/repos/o/r/issues?state=open&labels=merge%3Aready", "/repos/o/r/actions/runs/5/jobs"])

    def test_default_branch_is_read_once(self):
        f, api = gh(FakeApi().on("GET", "/repos/o/r", {"default_branch": "main"}))
        f.default_branch(); f.default_branch(); f.default_branch()
        self.assertEqual(len(api.calls), 1)

    def test_list_pages_use_their_key(self):
        f, _ = gh(FakeApi().on("GET", "/repos/o/r/actions/runs/5/jobs", {"jobs": [{"name": "b"}]}))
        self.assertEqual(f.run_jobs(5), [{"name": "b"}])

    def test_writes(self):
        f, api = gh(FakeApi().on("DELETE", "/repos/o/r/", {}).on("PATCH", "/repos/o/r/", {})
                    .on("PUT", "/repos/o/r/", {"merged": True}).on("POST", "/repos/o/r/", {}))
        f.remove_label(3, "merge:ready"); f.close_issue(3); f.close_issue(4, "not_planned")
        f.merge_pr(7, "squash", "abc"); f.dispatch_workflow("post.yml", "batch/x")
        self.assertEqual(api.writes(), [
            ("DELETE", "/repos/o/r/issues/3/labels/merge%3Aready", None),
            ("PATCH", "/repos/o/r/issues/3", {"state": "closed", "state_reason": "completed"}),
            ("PATCH", "/repos/o/r/issues/4", {"state": "closed", "state_reason": "not_planned"}),
            ("PUT", "/repos/o/r/pulls/7/merge", {"merge_method": "squash", "sha": "abc"}),
            ("POST", "/repos/o/r/actions/workflows/post.yml/dispatches", {"ref": "batch/x"})])

    def test_new_calls_raise_forge_errors(self):
        f, _ = gh(FakeApi().on("PUT", "/repos/o/r/pulls/7/merge", ApiError(409, "sha changed")))
        with self.assertRaises(ForgeError) as c:
            f.merge_pr(7, "squash", "abc")
        self.assertEqual(c.exception.status, 409)


class HttpApiTest(unittest.TestCase):
    class Resp:
        def __init__(self, data):
            self.data = data

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps(self.data).encode()

    def test_paged_walks_pages_until_short_page(self):
        urls = []
        pages = {1: 100, 2: 100, 3: 3}

        def urlopen(req, timeout=None):
            urls.append(req.full_url)
            page = int(req.full_url.rsplit("page=", 1)[1])
            return self.Resp({"workflow_runs": [{"id": page * 1000 + i} for i in range(pages[page])]})

        api = HttpApi("t", "o/r", base="https://x")
        with mock.patch("urllib.request.urlopen", urlopen):
            out = api.paged("/repos/o/r/actions/runs?head_sha=abc", "workflow_runs")
        self.assertEqual(len(out), 203)
        self.assertEqual(urls, [f"https://x/repos/o/r/actions/runs?head_sha=abc&per_page=100&page={n}"
                                for n in (1, 2, 3)])

    def test_paged_plain_list_without_query(self):
        calls = []
        api = HttpApi("t", "o/r")
        api.get = lambda path: calls.append(path) or [1, 2]
        self.assertEqual(api.paged("/p"), [1, 2])
        self.assertEqual(calls, ["/p?per_page=100&page=1"])

    def test_sends_the_token_and_json_body(self):
        seen = []

        def urlopen(req, timeout=None):
            seen.append((req.get_method(), req.full_url, req.get_header("Authorization"), req.data))
            return self.Resp({"ok": 1})

        with mock.patch("urllib.request.urlopen", urlopen):
            self.assertEqual(GitHubForge(api=HttpApi("tok", "o/r", base="https://x")).add_comment(3, "hi"), {"ok": 1})
        self.assertEqual(seen, [("POST", "https://x/repos/o/r/issues/3/comments", "Bearer tok", b'{"body": "hi"}')])

    def test_dry_run_refuses_writes_locally(self):
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("network")):
            with self.assertRaises(RuntimeError):
                HttpApi("t", "o/r", dry_run=True).request("PUT", "/x")
            with self.assertRaises(RuntimeError):
                GitHubForge(api=HttpApi("t", "o/r", dry_run=True)).merge_pr(7, "squash", "abc")

    def test_http_errors_become_forge_errors(self):
        import io
        import urllib.error
        err = urllib.error.HTTPError("u", 404, "nf", {}, io.BytesIO(b"gone"))
        with mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(ForgeError) as c:
                GitHubForge(api=HttpApi("t", "o/r")).get_pr(1)
        self.assertEqual((c.exception.status, str(c.exception)), (404, "HTTP 404: gone"))


class FakeForgeTest(unittest.TestCase):
    def test_follows_the_interface(self):
        for name in vars(Forge):
            if not name.startswith("_"):
                self.assertTrue(hasattr(FakeForge, name))

    def test_comments_and_missing(self):
        f = FakeForge(prs={1: {"state": "open", "base": {"ref": "next"}, "head": {"ref": "b"}}})
        c = f.add_comment(1, "a")
        f.update_comment(c["id"], "b")
        self.assertEqual(f.list_comments(1)[0]["body"], "b")
        self.assertEqual(len(f.list_prs(base="next", head="o:b")), 1)
        self.assertEqual(f.list_prs(state="closed"), [])
        with self.assertRaises(ForgeError):
            f.get_issue(5)

    def test_merge_bot_methods(self):
        f = FakeForge(
            issues={1: {"number": 1, "state": "open", "labels": [{"name": "merge:ready"}]},
                    2: {"number": 2, "state": "open", "labels": []},
                    3: {"number": 3, "state": "closed", "labels": [{"name": "merge:ready"}]}},
            jobs={5: [{"name": "b"}]}, compares={("main", "abc"): {"status": "behind", "ahead_by": 0}}, default="trunk")
        self.assertEqual([i["number"] for i in f.list_issues("open", "merge:ready")], [1])
        self.assertEqual([i["number"] for i in f.list_issues("all")], [1, 2, 3])
        self.assertEqual(f.run_jobs(5), [{"name": "b"}])
        self.assertEqual(f.run_jobs(6), [])
        self.assertEqual(f.default_branch(), "trunk")
        self.assertEqual(f.compare("main", "abc")["status"], "behind")
        with self.assertRaises(ForgeError):
            f.compare("main", "other")
        f.remove_label(1, "merge:ready"); f.close_issue(2); f.merge_pr(7, "merge", "abc"); f.dispatch_workflow("p.yml", "b")
        self.assertEqual(f.issues[2]["state"], "closed")
        self.assertEqual(f.writes, [("remove_label", 1, "merge:ready"), ("close_issue", 2, "completed"),
                                    ("merge_pr", 7, "merge", "abc"), ("dispatch_workflow", "p.yml", "b")])
        self.assertIn(("run_jobs", 5), f.reads)


if __name__ == "__main__":
    unittest.main()
