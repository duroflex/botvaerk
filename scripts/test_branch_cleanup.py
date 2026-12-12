import io
import os
import re
import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone

import branch_cleanup as bc

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
WF = open(os.path.join(ROOT, ".github", "workflows", "branch-cleanup.yml"), encoding="utf-8").read()
NOW = datetime(2026, 12, 12, tzinfo=timezone.utc)
OLD = (NOW - timedelta(days=3)).isoformat()
NEW = (NOW - timedelta(hours=2)).isoformat()


def http_error(code):
    return urllib.error.HTTPError("u", code, "x", {}, None)


class FakeApi:
    """branches: name -> tip date; open_heads/open_bases: names; prs: name -> list of PRs with that head."""
    repo, base = "o/r", "https://api.test"

    def __init__(self, branches, open_heads=(), open_bases=(), prs=None, fail_delete=()):
        self.branches, self.open_heads, self.open_bases = branches, set(open_heads), set(open_bases)
        self.prs, self.fail_delete, self.deleted = prs or {}, set(fail_delete), []

    def get(self, path):
        if path.endswith("/repos/o/r"):
            return {"default_branch": "trunk"}
        if path.startswith("pulls?state=open&head=o%3A"):
            return [{}] if path.split("o%3A", 1)[1] in self.open_heads else []
        if path.startswith("pulls?state=open&base="):
            return [{}] if path.split("base=", 1)[1] in self.open_bases else []
        name = path.split("branches/", 1)[1]
        if name not in self.branches:
            raise http_error(404)
        return {"commit": {"commit": {"committer": {"date": self.branches[name]}}}}

    def paginate(self, path):
        if path == "branches":
            return [{"name": n} for n in self.branches]
        return self.prs.get(path.split("o%3A", 1)[1], [])

    def delete(self, path):
        name = path.split("heads/", 1)[1]
        if name in self.fail_delete:
            raise http_error(500)
        self.deleted.append(name)


def closed(number=1, merged=None):
    return {"number": number, "state": "closed", "merged_at": merged}


def run(api, listed=(), stale=False, dry_run=False):
    out = io.StringIO()
    result = bc.run(api, list(listed), stale, dry_run, out)
    return result, out.getvalue()


class Rules(unittest.TestCase):
    def check(self, name, listed=True, stale=False, **kw):
        api = FakeApi({name: OLD, "trunk": OLD}, **kw)
        return bc.Cleanup(api, stale, now=NOW).check(name, listed)

    def test_listed_old_branch_is_deletable(self):
        self.assertEqual(self.check("claude/x"), ("listed", None))

    def test_never_names_even_when_listed(self):
        for name in ("main", "release", "test", "next", "trunk"):
            self.assertEqual(self.check(name)[1], "protected branch name")

    def test_invalid_names(self):
        for name in ("a*", "a b", "a..b", "-x", "a/", "a.lock", "../x"):
            self.assertEqual(self.check(name)[1], "not a plain branch name")

    def test_open_pr_head_or_base_blocks(self):
        self.assertEqual(self.check("x", open_heads=["x"])[1], "head or base of an open PR")
        self.assertEqual(self.check("x", open_bases=["x"])[1], "head or base of an open PR")

    def test_rc_and_dependabot_only_when_listed_and_not_in_open_pr(self):
        for name in ("rc/1.0", "dependabot/pip/x"):
            self.assertEqual(self.check(name, listed=False, stale=True, prs={name: [closed()]})[0], None)
            self.assertEqual(self.check(name)[0], "listed")
            self.assertEqual(self.check(name, open_heads=[name])[1], "head or base of an open PR")

    def test_tip_newer_than_24h_is_skipped_and_missing_branch_is_gone(self):
        api = FakeApi({"x": NEW})
        self.assertEqual(bc.Cleanup(api, False, now=NOW).check("x", True)[1], "tip commit is newer than 24 h")
        self.assertEqual(bc.Cleanup(api, False, now=NOW).check("y", True)[1], "branch is already gone")

    def test_stale_means_latest_pr_closed_unmerged(self):
        self.assertEqual(self.check("x", False, True, prs={"x": [closed(3)]}), ("PR #3 was closed unmerged", None))
        self.assertEqual(self.check("x", False, True, prs={"x": [closed(3, "2026-01-01T00:00:00Z")]})[1], bc.NO_RULE)
        self.assertEqual(self.check("x", False, True, prs={"x": [closed(2), closed(3, "2026-01-01T00:00:00Z")]})[1], bc.NO_RULE)
        self.assertEqual(self.check("x", False, True, prs={"x": [closed(2, "2026-01-01T00:00:00Z"), closed(3)]})[0], "PR #3 was closed unmerged")
        self.assertEqual(self.check("x", False, True)[1], bc.NO_RULE)
        self.assertEqual(self.check("x", False, False, prs={"x": [closed()]})[1], bc.NO_RULE)


class Run(unittest.TestCase):
    def test_deletes_listed_and_stale_and_skips_with_reasons(self):
        api = FakeApi({"a": OLD, "b": OLD, "c": NEW, "keep": OLD, "trunk": OLD},
                      prs={"b": [closed(5)], "keep": [closed(6, "2026-01-01T00:00:00Z")]})
        (done, skipped, errors), out = run(api, ["a", "c", "gone"], stale=True)
        self.assertEqual((done, skipped, errors), (["a", "b"], 2, 0))
        self.assertEqual(api.deleted, ["a", "b"])
        self.assertIn("deleted b  # PR #5 was closed unmerged", out)
        self.assertIn("skipped c: tip commit is newer than 24 h", out)
        self.assertIn("skipped gone: branch is already gone", out)
        self.assertNotIn("keep", out)
        self.assertIn("# summary: 2 deleted, 2 skipped, 0 error(s) in o/r", out)

    def test_dry_run_deletes_nothing(self):
        api = FakeApi({"a": OLD})
        (done, _, _), out = run(api, ["a"], dry_run=True)
        self.assertEqual((done, api.deleted), (["a"], []))
        self.assertIn("would delete a  # listed", out)
        self.assertIn("# summary: 1 would be deleted", out)

    def test_api_error_is_counted_and_the_rest_continues(self):
        api = FakeApi({"a": OLD, "b": OLD}, fail_delete=["a"])
        (done, _, errors), out = run(api, ["a", "b"])
        self.assertEqual((done, errors, api.deleted), (["b"], 1, ["b"]))
        self.assertIn("error a:", out)


class Main(unittest.TestCase):
    def env(self, **kw):
        return {"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t", **kw}

    def test_missing_env_is_an_error(self):
        self.assertEqual(bc.main({}, io.StringIO()), 2)

    def test_dry_run_is_the_default_and_summary_lists_names(self):
        calls = {}
        orig = bc.run
        bc.run = lambda api, listed, stale, dry_run, out: calls.update(listed=listed, stale=stale, dry=dry_run) or (["a"], 0, 0)
        try:
            summary = os.path.join(tempfile.mkdtemp(), "s.md")
            self.assertEqual(bc.main(self.env(BRANCHES="a\nb  a", GITHUB_STEP_SUMMARY=summary), io.StringIO()), 0)
            self.assertEqual(calls, {"listed": ["a", "b"], "stale": False, "dry": True})
            self.assertIn("- `a`", open(summary).read())
            bc.main(self.env(DRY_RUN="false", STALE="true"), io.StringIO())
            self.assertEqual((calls["dry"], calls["stale"]), (False, True))
        finally:
            bc.run = orig


class Workflow(unittest.TestCase):
    def test_reusable_only_and_least_privilege(self):
        on = WF.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
        self.assertEqual(re.findall(r"^  (\w+):", on, re.M), ["workflow_call"])
        self.assertEqual(re.findall(r"^      (\w+):$", on, re.M), ["branches", "stale", "dry_run", "runs_on"])
        self.assertRegex(WF, r"\npermissions: \{\}\n")
        self.assertEqual(re.findall(r"^\s+([\w-]+): (?:read|write)$", WF, re.M), ["contents", "pull-requests"])
        self.assertIn("contents: write", WF)
        self.assertIn("pull-requests: read", WF)

    def test_dry_run_defaults_true_and_inputs_only_reach_the_script_through_env(self):
        self.assertRegex(WF, r"dry_run:\n(?:        .*\n)*?        default: true\n")
        self.assertNotIn("${{", "".join(re.findall(r"run: \|\n((?:          .*\n)+)", WF)))

    def test_no_caller_code_and_no_persisted_credentials(self):
        self.assertEqual(WF.count("actions/checkout@"), 1)
        self.assertNotIn("path: project", WF)
        self.assertEqual(WF.count("persist-credentials: false"), 1)
        self.assertEqual(WF.count("github.token"), 1)
        self.assertIn("python3 -I botvaerk/scripts/branch_cleanup.py", WF)


if __name__ == "__main__":
    unittest.main()
