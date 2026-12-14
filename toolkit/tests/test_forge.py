import unittest

from botvaerk_forge import Forge, ForgeError, GitHubForge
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


if __name__ == "__main__":
    unittest.main()
