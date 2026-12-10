"""Tests for botvaerk_merge_bot. Run: python3 -m unittest discover -s toolkit/tests -t toolkit"""
import unittest

import botvaerk_merge_bot as bot

REPO = "o/r"
CFG = {"target_branches": ["batch/*"], "required_checks": ["build"], "post_merge_workflow": "post.yml"}


def run_(i, name="build", conclusion="success", status="completed", app=1, suite=10):
    return {"id": i, "name": name, "status": status, "conclusion": conclusion,
            "completed_at": f"2026-01-01T00:00:{i:02d}Z" if status == "completed" else None,
            "app": {"id": app}, "check_suite": {"id": suite}}


def make_pr(**kw):
    pr = {"number": 7, "state": "open", "draft": False, "mergeable": True, "labels": [{"name": "merge:ready"}],
          "base": {"ref": "batch/x", "repo": {"full_name": REPO}},
          "head": {"sha": "abc", "repo": {"full_name": REPO}}}
    pr.update(kw)
    return pr


class FakeApi:
    def __init__(self, runs=None, files=None, default="main", pr=None, dry_run=False):
        self.repo, self.dry_run = REPO, dry_run
        self.runs = [run_(1)] if runs is None else runs
        self.files = files or [{"filename": "src/a.py"}]
        self.default, self.pr = default, pr or make_pr()
        self.writes, self.gets = [], []

    def get(self, path):
        self.gets.append(path)
        if path == f"/repos/{REPO}":
            return {"default_branch": self.default}
        if path.startswith(f"/repos/{REPO}/pulls/7"):
            return self.pr
        raise AssertionError(path)

    def paged(self, path, key=None):
        self.gets.append(path)
        if "check-runs" in path:
            return self.runs
        if path.endswith("/files"):
            return self.files
        if "pulls?state=open" in path:
            return [self.pr]
        raise AssertionError(path)

    def request(self, method, path, body=None):
        assert not self.dry_run, "write in dry-run"
        self.writes.append((method, path, body))
        return {}


def decide(api=None, cfg=None, pr=None):
    api = api or FakeApi()
    return bot.evaluate(api, pr or api.pr, cfg or CFG)


class Refusals(unittest.TestCase):
    def test_happy_path(self):
        self.assertEqual(decide(), ("merge", []))

    def test_base_not_matching_targets(self):
        pr = make_pr(base={"ref": "feature/x", "repo": {"full_name": REPO}})
        d, r = decide(FakeApi(pr=pr))
        self.assertEqual(d, "refuse")
        self.assertIn("target_branches", r[0])

    def test_hard_block_main_release_default_even_with_star(self):
        cfg = dict(CFG, target_branches=["*"])
        for base in ("main", "release", "trunk"):
            pr = make_pr(base={"ref": base, "repo": {"full_name": REPO}})
            d, r = decide(FakeApi(pr=pr, default="trunk"), cfg)
            self.assertEqual(d, "refuse", base)
            self.assertIn("never merged", r[0])

    def test_missing_check(self):
        d, r = decide(FakeApi(runs=[run_(1, name="other")]))
        self.assertEqual(d, "refuse")
        self.assertIn("no run", r[0])

    def test_failed_check(self):
        d, _ = decide(FakeApi(runs=[run_(1, conclusion="failure")]))
        self.assertEqual(d, "refuse")

    def test_empty_required_checks(self):
        d, _ = decide(cfg=dict(CFG, required_checks=[]))
        self.assertEqual(d, "refuse")

    def test_substring_name_does_not_count(self):
        d, _ = decide(FakeApi(runs=[run_(1, name="build (linux)")]))
        self.assertEqual(d, "refuse")

    def test_protected_paths(self):
        for f in (".github/workflows/a.yml", ".botvaerk/config.json", "toolkit/x.py"):
            d, r = decide(FakeApi(files=[{"filename": "ok.md"}, {"filename": f}]))
            self.assertEqual(d, "refuse", f)
            self.assertIn(f, r[0])

    def test_protected_path_by_rename(self):
        d, _ = decide(FakeApi(files=[{"filename": "x.yml", "previous_filename": ".github/workflows/a.yml"}]))
        self.assertEqual(d, "refuse")

    def test_mergeable_false_null_and_draft(self):
        self.assertEqual(decide(pr=make_pr(mergeable=False))[0], "refuse")
        d, r = decide(pr=make_pr(mergeable=None))
        self.assertEqual(d, "refuse")
        self.assertIn("not yet known", r[0])
        self.assertEqual(decide(pr=make_pr(draft=True))[0], "refuse")


class Checks(unittest.TestCase):
    def test_superseded_failure_then_success(self):
        self.assertEqual(decide(FakeApi(runs=[run_(1, conclusion="failure"), run_(2)]))[0], "merge")

    def test_newer_failure_after_success(self):
        self.assertEqual(decide(FakeApi(runs=[run_(1), run_(2, conclusion="failure")]))[0], "refuse")

    def test_pending_rerun_fails(self):
        d, r = decide(FakeApi(runs=[run_(1), run_(2, status="in_progress", conclusion=None)]))
        self.assertEqual(d, "refuse")
        self.assertIn("in_progress", r[0])

    def test_same_name_two_workflows_one_fails(self):
        runs = [run_(1, suite=10), run_(2, conclusion="failure", suite=11)]
        self.assertEqual(decide(FakeApi(runs=runs))[0], "refuse")
        runs = [run_(1, conclusion="failure", suite=10), run_(2, suite=11)]
        self.assertEqual(decide(FakeApi(runs=runs))[0], "refuse")

    def test_same_name_two_apps_one_fails(self):
        runs = [run_(1, app=1), run_(2, conclusion="failure", app=2)]
        self.assertEqual(decide(FakeApi(runs=runs))[0], "refuse")

    def test_same_name_two_workflows_both_succeed(self):
        self.assertEqual(decide(FakeApi(runs=[run_(1, suite=10), run_(2, suite=11)]))[0], "merge")


class Events(unittest.TestCase):
    def test_fork_ignored(self):
        pr = make_pr(head={"sha": "abc", "repo": {"full_name": "evil/r"}})
        api = FakeApi(pr=pr)
        self.assertEqual(decide(api)[0], "skip")
        res = bot.run(api, {"pull_request": {"number": 7}}, CFG, False)
        self.assertEqual(res[0]["decision"], "skip")
        self.assertEqual(api.writes, [])

    def test_deleted_fork_ignored(self):
        self.assertEqual(decide(pr=make_pr(head={"sha": "abc", "repo": None}))[0], "skip")

    def test_label_missing_skips_silently(self):
        api = FakeApi(pr=make_pr(labels=[]))
        res = bot.run(api, {"pull_request": {"number": 7}}, CFG, False)
        self.assertEqual(res[0]["decision"], "skip")
        self.assertEqual(api.writes, [])

    def test_workflow_run_finds_pr_by_head_sha(self):
        api = FakeApi()
        res = bot.run(api, {"workflow_run": {"head_sha": "abc"}}, CFG, False)
        self.assertEqual(res[0]["decision"], "merge")
        res = bot.run(FakeApi(), {"workflow_run": {"head_sha": "other"}}, CFG, False)
        self.assertEqual(res[0]["decision"], "skip")


class Writes(unittest.TestCase):
    EVENT = {"pull_request": {"number": 7}}

    def test_merge_uses_sha_and_squash_then_dispatch(self):
        api = FakeApi()
        bot.run(api, self.EVENT, CFG, False)
        self.assertEqual([w[0] for w in api.writes], ["PUT", "POST"])
        method, path, body = api.writes[0]
        self.assertTrue(path.endswith("/pulls/7/merge"))
        self.assertEqual(body, {"merge_method": "squash", "sha": "abc"})
        self.assertTrue(api.writes[1][1].endswith("/actions/workflows/post.yml/dispatches"))
        self.assertEqual(api.writes[1][2], {"ref": "batch/x"})

    def test_dispatch_only_after_merge_and_not_on_failed_merge(self):
        api = FakeApi()
        order = []
        def req(method, path, body=None):
            order.append(method)
            if method == "PUT":
                raise bot.ApiError(409, "sha changed")
            return {}
        api.request = req
        with self.assertRaises(bot.ApiError):
            bot.run(api, self.EVENT, CFG, False)
        self.assertEqual(order, ["PUT"])

    def test_no_dispatch_on_refusal(self):
        api = FakeApi(runs=[run_(1, conclusion="failure")])
        bot.run(api, self.EVENT, CFG, False)
        self.assertFalse(any("dispatches" in w[1] or w[0] == "PUT" for w in api.writes))

    def test_refusal_comments_with_footer_and_removes_label(self):
        api = FakeApi(runs=[run_(1, conclusion="failure")])
        bot.run(api, self.EVENT, CFG, False)
        (m1, p1, b1), (m2, p2, _) = api.writes
        self.assertEqual((m1, m2), ("POST", "DELETE"))
        self.assertTrue(p1.endswith("/issues/7/comments"))
        self.assertTrue(b1["body"].endswith(bot.FOOTER))
        self.assertIn("concluded failure", b1["body"])
        self.assertTrue(p2.endswith("/labels/merge%3Aready"))

    def test_dry_run_does_no_writes(self):
        for runs in (None, [run_(1, conclusion="failure")]):
            api = FakeApi(runs=runs, dry_run=True)  # FakeApi asserts on any write
            res = bot.run(api, self.EVENT, CFG, True)
            self.assertEqual(api.writes, [])
            self.assertIn(res[0]["decision"], ("merge", "refuse"))

    def test_real_api_blocks_writes_in_dry_run(self):
        with self.assertRaises(RuntimeError):
            bot.Api("t", REPO, dry_run=True).request("PUT", "/x")

    def test_split_list(self):
        self.assertEqual(bot.split_list("a, b\nc,,"), ["a", "b", "c"])


if __name__ == "__main__":
    unittest.main()
