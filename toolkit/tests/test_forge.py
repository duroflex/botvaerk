import contextlib
import http.server
import io
import json
import os
import threading
import unittest
import urllib.error
import urllib.parse
from unittest import mock

from botvaerk_forge import Forge, ForgeError, GitHubForge, HttpApi, open_forge
from botvaerk_forge.fake import FakeForge
from botvaerk_forge.client import ApiError, GhApi

from .fake_gh import FakeApi


def gh(api=None):
    api = api or FakeApi()
    return GitHubForge(api=api), api


def opening(call):
    return mock.patch("urllib.request.build_opener", lambda *a: mock.Mock(open=call))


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

    def test_reachable_from_reads_another_repository(self):
        path = "/repos/a/b/compare/main...abc?per_page=1"
        for status, want in (("behind", True), ("identical", True), ("ahead", False), ("diverged", False), (None, None)):
            with self.subTest(status=status):
                f, _ = gh(FakeApi().on("GET", path, {"status": status}))
                self.assertIs(f.reachable_from("a/b", "main", "abc"), want)
        f, _ = gh(FakeApi().on("GET", path, ApiError(404, "gone")))
        self.assertIsNone(f.reachable_from("a/b", "main", "abc"))
        f, _ = gh(FakeApi().on("GET", path, ApiError(500, "boom")))
        with self.assertRaises(ForgeError):
            f.reachable_from("a/b", "main", "abc")

    def test_issue_events_reads_every_page_of_the_events(self):
        api = mock.Mock()
        api.repo = "o/r"
        GitHubForge(api=api).issue_events("7")
        api.paged.assert_called_once_with("/repos/o/r/issues/7/events")

    def test_default_branch_is_read_once(self):
        f, api = gh(FakeApi().on("GET", "/repos/o/r", {"default_branch": "main"}))
        f.default_branch(); f.default_branch(); f.default_branch()
        self.assertEqual(len(api.calls), 1)

    def test_commit_check_runs_reads_the_check_runs_of_the_commit(self):
        f, api = gh(FakeApi().on("GET", "/repos/o/r/commits/abc/check-runs", lambda p, b: {"check_runs": [{"name": "t"}]}))
        self.assertEqual(f.commit_check_runs("abc"), [{"name": "t"}])
        self.assertEqual([c[1] for c in api.calls], ["/repos/o/r/commits/abc/check-runs"])
        fake = FakeForge(commit_checks={"abc": [{"name": "t"}]})
        self.assertEqual((fake.commit_check_runs("abc"), fake.commit_check_runs("x")), ([{"name": "t"}], []))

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


class GitHubForgeNextFlowCallsTest(unittest.TestCase):
    def test_reads_hit_the_right_paths(self):
        import base64
        text = base64.b64encode(b"checks\n").decode()
        f, api = gh(FakeApi().on("GET", "/repos/o/r/git/ref/heads/next", {"object": {"sha": "abc"}})
                    .on("GET", "/repos/o/r/contents/", {"content": text})
                    .on("GET", "/repos/o/r/git/trees/", {"tree": []})
                    .on("GET", "/repos/o/r/git/matching-refs/", [{"ref": "refs/heads/next-test/1"}, {"ref": "refs/heads/next-test/2"}]))
        self.assertEqual(f.branch_sha("next"), "abc")
        self.assertEqual(f.file_text(".botvaerk/flakes.txt", "main"), "checks\n")
        self.assertEqual(f.get_tree("t1"), {"tree": []})
        self.assertEqual(f.list_branches("next-test/"), ["next-test/1", "next-test/2"])
        self.assertEqual([c[1] for c in api.calls], [
            "/repos/o/r/git/ref/heads/next", "/repos/o/r/contents/.botvaerk/flakes.txt?ref=main",
            "/repos/o/r/git/trees/t1?recursive=1", "/repos/o/r/git/matching-refs/heads/next-test/"])

    def test_a_missing_file_is_none_other_errors_raise(self):
        f, _ = gh(FakeApi().on("GET", "/repos/o/r/contents/a", ApiError(404, "missing"))
                  .on("GET", "/repos/o/r/contents/b", ApiError(500, "boom")))
        self.assertIsNone(f.file_text("a", "main"))
        with self.assertRaises(ForgeError) as c:
            f.file_text("b", "main")
        self.assertEqual(c.exception.status, 500)

    def test_writes(self):
        f, api = gh(FakeApi().on("POST", "/repos/o/r/", {}).on("PATCH", "/repos/o/r/", {}).on("DELETE", "/repos/o/r/", {})
                    .on("PUT", "/repos/o/r/", {}))
        f.create_branch("next-test/1", "abc"); f.delete_branch("next-test/1"); f.move_branch("next", "def")
        f.move_branch("next", "ghi", force=True); f.merge_branch("next", "main0", "Merge main into next")
        f.update_pr_branch(7, "abc"); f.close_pr(7); f.create_issue("t", "b"); f.create_issue("t", "b", ["next-red"])
        f.create_tree("base", [{"path": "a"}]); f.create_commit("m", "tree", ["p"]); f.rerun_failed_jobs(5)
        f.dispatch_workflow("a b.yml", "next"); f.dispatch_workflow("gate.yml", "x", {"pr": "5"})
        self.assertEqual(api.writes(), [
            ("POST", "/repos/o/r/git/refs", {"ref": "refs/heads/next-test/1", "sha": "abc"}),
            ("DELETE", "/repos/o/r/git/refs/heads/next-test/1", None),
            ("PATCH", "/repos/o/r/git/refs/heads/next", {"sha": "def", "force": False}),
            ("PATCH", "/repos/o/r/git/refs/heads/next", {"sha": "ghi", "force": True}),
            ("POST", "/repos/o/r/merges", {"base": "next", "head": "main0", "commit_message": "Merge main into next"}),
            ("PUT", "/repos/o/r/pulls/7/update-branch", {"expected_head_sha": "abc"}),
            ("PATCH", "/repos/o/r/pulls/7", {"state": "closed"}),
            ("POST", "/repos/o/r/issues", {"title": "t", "body": "b"}),
            ("POST", "/repos/o/r/issues", {"title": "t", "body": "b", "labels": ["next-red"]}),
            ("POST", "/repos/o/r/git/trees", {"base_tree": "base", "tree": [{"path": "a"}]}),
            ("POST", "/repos/o/r/git/commits", {"message": "m", "tree": "tree", "parents": ["p"]}),
            ("POST", "/repos/o/r/actions/runs/5/rerun-failed-jobs", None),
            ("POST", "/repos/o/r/actions/workflows/a%20b.yml/dispatches", {"ref": "next"}),
            ("POST", "/repos/o/r/actions/workflows/gate.yml/dispatches", {"ref": "x", "inputs": {"pr": "5"}})])

    def test_convert_to_draft_uses_the_node_id_and_never_trusts_a_200(self):
        ok = {"data": {"convertPullRequestToDraft": {"pullRequest": {"isDraft": True}}}}
        f, api = gh(FakeApi().on("POST", "/graphql", ok))
        f.convert_to_draft({"number": 5, "node_id": "PR_5"})
        self.assertEqual(api.calls[0][2]["variables"], {"id": "PR_5"})
        with self.assertRaises(RuntimeError):
            f.convert_to_draft({"number": 5})
        f, _ = gh(FakeApi().on("POST", "/graphql", {"errors": [{"message": "Resource not accessible"}]}))
        with self.assertRaises(ForgeError) as c:
            f.convert_to_draft({"number": 5, "node_id": "PR_5"})
        self.assertIn("Resource not accessible", c.exception.message)

    def test_dry_run_follows_the_client(self):
        self.assertTrue(GitHubForge(api=HttpApi("t", "o/r", dry_run=True)).dry_run)
        self.assertFalse(GitHubForge(api=HttpApi("t", "o/r")).dry_run)
        self.assertFalse(GitHubForge(api=FakeApi()).dry_run)


class OpenForgeTest(unittest.TestCase):
    def test_picks_by_argument_then_environment_then_github(self):
        seen = []
        with mock.patch.dict("botvaerk_forge.FORGES", {"x": lambda *a: seen.append(a) or "X"}):
            with mock.patch.dict("os.environ", {"BOTVAERK_FORGE": "x"}):
                self.assertEqual(open_forge("o/r", "t", True), "X")
                self.assertIsInstance(open_forge("o/r", name="github"), GitHubForge)
            with mock.patch.dict("os.environ", {"BOTVAERK_FORGE": ""}):
                self.assertIsInstance(open_forge("o/r"), GitHubForge)
                self.assertEqual(open_forge("o/r", name="x"), "X")
        self.assertEqual(seen, [("o/r", "t", True), ("o/r", None, False)])

    def test_unknown_name_is_refused_in_plain_words(self):
        with mock.patch.dict("os.environ", {"BOTVAERK_FORGE": "gitlub"}), self.assertRaises(ForgeError) as cm:
            open_forge("o/r")
        self.assertIn("unknown forge 'gitlub'", str(cm.exception))
        self.assertIn("known: github", str(cm.exception))

    def test_token_picks_the_client_and_dry_run_refuses_writes(self):
        self.assertIsInstance(open_forge("o/r", "").api, HttpApi)
        with self.assertRaises(RuntimeError):
            open_forge("o/r", dry_run=True).add_comment(1, "x")


class GateAndContextCallsTest(unittest.TestCase):
    def test_compare_full_refuses_a_cut_list(self):
        f, _ = gh(FakeApi().on("GET", "/repos/o/r/compare/a...b", {"commits": [], "files": [{}] * 300}))
        with self.assertRaises(ValueError):
            f.compare_full("a", "b")

    def test_only_a_404_status_means_missing(self):
        for status, message in ((500, "Not Found 404"), (403, "404")):
            f, _ = gh(FakeApi().on("GET", "/repos/o/r/contents/a", ApiError(status, message)))
            with self.assertRaises(ForgeError):
                f.file_content("a", "s")
        f, _ = gh(FakeApi().on("GET", "/repos/o/r/contents/a", ApiError(404, "gone")))
        self.assertIsNone(f.file_content("a", "s"))

    def test_blob_branch_commit_and_other_repo(self):
        f, api = gh(FakeApi().on("GET", "/repos/o/r/git/blobs/s", {"encoding": "base64", "content": "aGk="})
                    .on("GET", "/repos/o/r/git/ref/heads/main", {"object": {"type": "tag", "sha": "x"}})
                    .on("GET", "/repos/a/b/actions/runs/7", {"id": 7}))
        self.assertEqual((f.blob("s"), f.branch_commit("main")), (b"hi", ""))
        self.assertEqual(f.for_repo("a/b").get_run("7"), {"id": 7})
        self.assertEqual(f.repo, "o/r")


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
        with opening(urlopen):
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

        with opening(urlopen):
            self.assertEqual(GitHubForge(api=HttpApi("tok", "o/r", base="https://x")).add_comment(3, "hi"), {"ok": 1})
        self.assertEqual(seen, [("POST", "https://x/repos/o/r/issues/3/comments", "Bearer tok", b'{"body": "hi"}')])

    def test_dry_run_refuses_writes_locally(self):
        with opening(mock.Mock(side_effect=AssertionError("network"))):
            with self.assertRaises(RuntimeError):
                HttpApi("t", "o/r", dry_run=True).request("PUT", "/x")
            with self.assertRaises(RuntimeError):
                GitHubForge(api=HttpApi("t", "o/r", dry_run=True)).merge_pr(7, "squash", "abc")

    def test_http_errors_become_forge_errors(self):
        import io
        import urllib.error
        err = urllib.error.HTTPError("u", 404, "nf", {}, io.BytesIO(b"gone"))
        with opening(mock.Mock(side_effect=err)):
            with self.assertRaises(ForgeError) as c:
                GitHubForge(api=HttpApi("t", "o/r")).get_pr(1)
        self.assertEqual((c.exception.status, str(c.exception)), (404, "HTTP 404: gone"))

    def test_http_errors_are_closed(self):
        import io
        import urllib.error
        api = HttpApi("t", "o/r")
        for name, target, call in (
                ("request", "urllib.request.OpenerDirector.open", lambda: api.request("GET", "/x")),
                ("download", "urllib.request.OpenerDirector.open", lambda: api.download("/x"))):
            with self.subTest(name):
                body = io.BytesIO(b"gone")
                err = urllib.error.HTTPError("u", 404, "nf", {}, body)
                with mock.patch(target, side_effect=err):
                    with self.assertRaises(ApiError):
                        call()
                self.assertTrue(body.closed)


class FilePathQuotingTest(unittest.TestCase):
    """A workflow name with `?` or `#` must not change which file (or ref) is read."""

    def test_file_text_encodes_the_path(self):
        seen = []

        class Api:
            repo = "o/r"

            def get(self, path):
                seen.append(path)
                return {"content": ""}
        GitHubForge(api=Api()).file_text(".github/workflows/a?b#c d.yml", "s")
        self.assertEqual(seen, ["/repos/o/r/contents/.github/workflows/a%3Fb%23c%20d.yml?ref=s"])

    def test_context_read_encodes_the_path(self):
        from botvaerk_checks.context.github import GitHubContext
        seen = []

        def gh(path):
            seen.append(path)
            return {"head": {"sha": "s"}} if path.endswith("/pulls/1") else None
        GitHubContext("o/r", 1, gh=gh).read(".github/workflows/a?b.yml")
        self.assertEqual(seen[-1], "repos/o/r/contents/.github/workflows/a%3Fb.yml?ref=s")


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

    def test_next_flow_methods(self):
        f = FakeForge(branches={"next": "b0"}, texts={("flakes", "main"): "checks\n"}, trees={"t": {"tree": []}},
                      prs={7: {"number": 7, "state": "open", "draft": False}})
        self.assertEqual(f.branch_sha("next"), "b0")
        with self.assertRaises(ForgeError):
            f.branch_sha("gone")
        self.assertEqual((f.file_text("flakes", "main"), f.file_text("flakes", "dev")), ("checks\n", None))
        self.assertEqual(f.get_tree("t"), {"tree": []})
        f.create_branch("next-test/1", "b1"); f.create_branch("other", "b2")
        self.assertEqual(f.list_branches("next-test/"), ["next-test/1"])
        f.move_branch("next", "b3"); f.delete_branch("next-test/1")
        self.assertEqual((f.branches["next"], "next-test/1" in f.branches), ("b3", False))
        f.convert_to_draft({"number": 7}); f.close_pr(7)
        self.assertEqual((f.prs[7]["draft"], f.prs[7]["state"]), (True, "closed"))
        issue = f.create_issue("t", "b", ["next-red"])
        self.assertEqual((f.issues[issue["number"]]["title"], f.issues[issue["number"]]["labels"]), ("t", [{"name": "next-red"}]))
        f.merge_branch("next", "main0", "m"); f.update_pr_branch(7, "abc"); f.rerun_failed_jobs(5)
        f.create_tree("base", [1]); f.create_commit("m", "tree", ["p"]); f.dispatch_workflow("g.yml", "x", {"pr": "7"})
        self.assertEqual([w[0] for w in f.writes[-6:]], ["merge_branch", "update_pr_branch", "rerun_failed_jobs",
                                                          "create_tree", "create_commit", "dispatch_workflow"])
        self.assertEqual(f.writes[-1], ("dispatch_workflow", "g.yml", "x", {"pr": "7"}))

    def test_dry_run_is_a_plain_flag(self):
        self.assertFalse(FakeForge().dry_run)
        self.assertTrue(FakeForge(dry_run=True).dry_run)


class HttpApiHostTest(unittest.TestCase):
    PATHS = ("repos/o/r", "/repos/o/r", "//other.example/x", "@other.example/x", ".other.example/x",
             "https://other.example/x", "\\\\other.example/x", "?a=//other.example")

    def test_every_request_goes_to_the_api_host(self):
        seen = []

        def opened(req, timeout=None):
            seen.append(urllib.parse.urlsplit(req.full_url))
            answer = mock.MagicMock()
            answer.__enter__.return_value.read.return_value = b"{}"
            return answer
        api = HttpApi("t", "o/r")
        with opening(opened):
            for path in self.PATHS:
                api.get(path)
                api.download(path)
        self.assertEqual({(u.scheme, u.netloc) for u in seen}, {("https", "api.github.com")})
        self.assertEqual(len(seen), 2 * len(self.PATHS))


class GitHubForgeScriptCallsTest(unittest.TestCase):
    def test_a_token_client_takes_a_path_with_or_without_the_slash(self):
        urlopen = mock.MagicMock()
        with opening(urlopen):
            urlopen.return_value.__enter__.return_value.read.return_value = b"{}"
            forge = GitHubForge(api=HttpApi("t", "o/r"))
            forge.raw_get("repos/o/r")
            forge.get_pr(1)
        self.assertEqual([c.args[0].full_url for c in urlopen.call_args_list],
                         ["https://api.github.com/repos/o/r", "https://api.github.com/repos/o/r/pulls/1"])

    def test_paging_stops_at_the_item_or_the_page_limit(self):
        f, api = gh(FakeApi().on("GET", "repos/o/r/", [{"u": 1}] * 100))
        self.assertEqual(len(f.recent_closed_prs(stop=lambda i: True)), 100)
        self.assertEqual(len(f.recent_closed_prs(max_pages=2)), 200)
        url = "repos/o/r/pulls?state=closed&sort=updated&direction=desc&per_page=100&page="
        self.assertEqual([c[1] for c in api.calls], [url + "1", url + "1", url + "2"])

    def test_tag_calls_run_gh(self):
        answers = iter([(1, "", "gh: Not Found (HTTP 404)"), (1, "", "boom (HTTP 500)"),
                        (1, 'HTTP/2 403 no\r\nX-A: b\r\n\r\n{"m":1}', "gh: no")])
        cmds = []

        def run(cmd, **kw):
            cmds.append(cmd)
            code, out, err = next(answers)
            return mock.Mock(returncode=code, stdout=out, stderr=err)
        f = GitHubForge(api=GhApi("o/r", run=run, gh="/x/gh"))
        self.assertIsNone(f.tag_ref("v1"))
        with self.assertRaises(ForgeError) as c:
            f.tag_ref("v1")
        self.assertIn("gh api repos/o/r/git/ref/tags/v1 failed (exit 1)", c.exception.message)
        r = f.create_tag("v1", "abc", with_headers=True)
        self.assertEqual((r.ok, r.status, r.head, r.body), (False, 403, ("HTTP/2 403 no", "X-A: b"), '{"m":1}'))
        self.assertEqual(cmds[-1], ["/x/gh", "api", "-i", "repos/o/r/git/refs", "-f", "ref=refs/tags/v1", "-f", "sha=abc"])


class RedirectAndPreviewTest(unittest.TestCase):
    def serve(self, answer):
        seen = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.headers.get("Authorization"))
                status, headers, body = answer()
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            log_message = lambda *a: None

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}", seen

    def test_a_redirect_to_another_host_goes_without_the_token(self):
        other, there = self.serve(lambda: (200, {}, b'{"ok": 1}'))
        base, here = self.serve(lambda: (302, {"Location": other + "/x"}, b""))
        with mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1"}):
            self.assertEqual(HttpApi("tok", "o/r", base=base).get("repos/o/r"), {"ok": 1})
        self.assertEqual((here, there), (["Bearer tok"], [None]))

    def test_preview_prints_a_write_and_sends_nothing(self):
        forge = GitHubForge(api=HttpApi("t", "o/r", dry_run=True, preview=True))
        with opening(mock.Mock(side_effect=AssertionError("network"))), contextlib.redirect_stderr(io.StringIO()) as err:
            forge.create_label("cleanup", "c5def5")
            forge.delete_branch("x")
        self.assertEqual(err.getvalue(), 'DRY-RUN POST labels {"name": "cleanup", "color": "c5def5"}\n'
                         "DRY-RUN DELETE git/refs/heads/x \n")

    def test_a_label_that_exists_is_no_error_and_other_refusals_are(self):
        for status, raised in ((422, False), (403, True)):
            forge, _ = gh(FakeApi().on("POST", "/repos/o/r/labels", ApiError(status, "no")))
            with self.assertRaises(ForgeError) if raised else contextlib.nullcontext():
                forge.create_label("a", "ededed")

    def test_rate_limits_are_told_apart_from_other_refusals(self):
        for code, headers, body, limited in ((429, {}, b"", True), (403, {"Retry-After": "1"}, b"", True),
                                             (403, {"X-RateLimit-Remaining": "0"}, b"", True), (403, {}, b"You have exceeded a secondary rate limit", True),
                                             (403, {}, b"Resource not accessible", False), (500, {}, b"", False)):
            err = urllib.error.HTTPError("u", code, "x", headers, io.BytesIO(body))
            with opening(mock.Mock(side_effect=err)), self.assertRaises(ForgeError) as c:
                GitHubForge(api=HttpApi("t", "o/r")).get_pr(1)
            self.assertEqual((c.exception.rate_limited, c.exception.brief()), (limited, f"HTTP Error {code}: x"), body)


if __name__ == "__main__":
    unittest.main()
