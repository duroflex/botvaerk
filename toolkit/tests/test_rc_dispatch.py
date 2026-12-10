"""Tests of botvaerk_rc.gh_dispatch and the GhApi wrapper (no network)."""
import subprocess
import unittest

from botvaerk_rc import gh_dispatch as gd
from botvaerk_rc.gh_rest import ApiError, GhApi

from .fake_gh import FakeApi

SHA = "h" * 40


def pr_api(runs=()):
    return (FakeApi().on("GET", "repos/o/r/pulls/9", {"head": {"ref": "batch/5-a", "sha": SHA}})
            .on("GET", "repos/o/r/actions/workflows/", {"workflow_runs": list(runs)})
            .on("POST", "repos/o/r/actions/workflows/", {}).on("POST", "repos/o/r/issues/9/comments", {}))


def run(event="workflow_dispatch", sha=SHA, branch="batch/5-a", title="x"):
    return {"event": event, "head_sha": sha, "head_branch": branch, "display_title": title}


class ParseTest(unittest.TestCase):
    def test_names(self):
        self.assertEqual(gd.parse_workflows("a.yml, b.yaml\nc-d_e.yml"), ["a.yml", "b.yaml", "c-d_e.yml"])
        self.assertEqual(gd.parse_workflows(""), [])
        for bad in ("../x.yml", "a/b.yml", "a.txt", "-a.yml", "a.yml;rm", ".github/workflows/a.yml"):
            with self.assertRaises(ValueError, msg=bad):
                gd.parse_workflows(bad)


    def test_pr_input_must_be_a_subset_of_the_dispatched_workflows(self):
        self.assertEqual(gd.parse_dispatch_lists("a.yml gate.yml", "gate.yml"), (["a.yml", "gate.yml"], ["gate.yml"]))
        self.assertEqual(gd.parse_dispatch_lists("", ""), ([], []))
        with self.assertRaises(ValueError):
            gd.parse_dispatch_lists("a.yml", "gate.yml")


class DispatchTest(unittest.TestCase):
    def test_no_workflows_configured_dispatches_and_comments_nothing(self):
        api = pr_api()
        results, text = gd.run(api, 9, [])
        self.assertEqual((results, text), ([], "none configured"))
        self.assertEqual(api.writes(), [])

    def test_only_pr_input_workflows_get_the_pr_number(self):
        api = pr_api()
        gd.run(api, 9, ["a.yml", "gate.yml"], ["gate.yml"])
        d = api.made("POST", "repos/o/r/actions/workflows/")
        self.assertEqual([c[2] for c in d], [{"ref": "batch/5-a"}, {"ref": "batch/5-a", "inputs": {"pr": "9"}}])

    def test_existing_run_skips_and_a_full_skip_is_quiet(self):
        api = pr_api([run()])
        results, _ = gd.run(api, 9, ["a.yml"])
        self.assertEqual(results, [("a.yml", gd.SKIPPED)])
        self.assertEqual(api.writes(), [])

    def test_only_pull_request_and_dispatch_runs_on_this_head_count(self):
        for bad in (run("push"), run("schedule"), run(sha="z" * 40), run(branch="other")):
            self.assertEqual(gd.run(pr_api([bad]), 9, ["a.yml"])[0], [("a.yml", gd.DISPATCHED)], bad)
        self.assertEqual(gd.run(pr_api([run("pull_request")]), 9, ["a.yml"])[0], [("a.yml", gd.SKIPPED)])

    def test_per_pr_run_must_name_this_pr_exactly(self):
        for title, pr, want in (("gate #12", 12, True), ("gate #123", 12, False), ("gate #12 (retry)", 12, True),
                                ("gate #12", 123, False), ("", 12, False)):
            api = FakeApi().on("GET", "repos/o/r/actions/workflows/", {"workflow_runs": [run(title=title)]})
            self.assertEqual(gd.has_run(api, "g.yml", SHA, "batch/5-a", pr), want, (title, pr))

    def test_failed_dispatch_and_lookup_are_reported_and_commented(self):
        api = pr_api().first("POST", "repos/o/r/actions/workflows/b.yml", ApiError(422, "no trigger"))
        api.first("GET", "repos/o/r/actions/workflows/c.yml/runs", ApiError(500, "x"))
        results, _ = gd.run(api, 9, ["a.yml", "b.yml", "c.yml"])
        self.assertEqual([r[0] for r in results if r[1].startswith(gd.FAILED)], ["b.yml", "c.yml"])
        self.assertEqual(gd.failed(results), ["b.yml", "c.yml"])
        self.assertIn("waits", api.made("POST", "repos/o/r/issues/9/comments")[0][2]["body"])

    def test_dry_run_changes_nothing(self):
        api = pr_api()
        results, _ = gd.run(api, 9, ["a.yml"], dry_run=True)
        self.assertEqual(results, [("a.yml", gd.WOULD)])
        self.assertEqual(api.writes(), [])

    def test_unreadable_pr_raises(self):
        with self.assertRaises(ApiError):
            gd.run(FakeApi(), 9, ["a.yml"])


class GhApiTest(unittest.TestCase):
    def api(self, out):
        calls = []

        def runner(cmd, **kw):
            calls.append((cmd, kw))
            return out
        return GhApi("o/r", run=runner), calls

    def cp(self, code=0, out="", err=""):
        return subprocess.CompletedProcess([], code, out, err)

    def test_request_fills_repo_and_parses_json(self):
        api, calls = self.api(self.cp(out='{"a": 1}'))
        self.assertEqual(api.request("POST", "repos/{repo}/x", {"k": 1}), {"a": 1})
        self.assertEqual(calls[0][0], ["gh", "api", "-X", "POST", "repos/o/r/x", "--input", "-"])
        self.assertEqual(calls[0][1]["input"], '{"k": 1}')

    def test_errors_carry_the_status(self):
        api, _ = self.api(self.cp(1, err="gh: Not Found (HTTP 404)"))
        with self.assertRaises(ApiError) as c:
            api.get("x")
        self.assertEqual(c.exception.status, 404)
        api, _ = self.api(self.cp(0, out="not json"))
        with self.assertRaises(ApiError):
            api.get("x")

    def test_missing_gh_is_an_api_error(self):
        def boom(*a, **k):
            raise FileNotFoundError("gh")
        with self.assertRaises(ApiError):
            GhApi("o/r", run=boom).get("x")

    def test_paged_reads_every_page(self):
        pages = [self.cp(out="[" + ",".join(["1"] * 100) + "]"), self.cp(out="[2]")]
        api = GhApi("o/r", run=lambda *a, **k: pages.pop(0))
        self.assertEqual(len(api.paged("p")), 101)


if __name__ == "__main__":
    unittest.main()
