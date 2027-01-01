import io
import os
import re
import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone

import branch_cleanup as bc
from botvaerk_forge import ForgeError
from botvaerk_forge import ForgeError
from tests.path_forge import over

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
WF = open(os.path.join(ROOT, ".github", "workflows", "reusable-branch-cleanup.yml"), encoding="utf-8").read()
NOW = datetime(2026, 12, 12, tzinfo=timezone.utc)
BOT = {"name": "github-actions[bot]", "email": "41898282+github-actions[bot]@users.noreply.github.com"}
PICK = "a" * 40  # the commit on trunk that a hotfix tip says it was picked from
OLD = (NOW - timedelta(days=3)).isoformat()
NEW = (NOW - timedelta(hours=2)).isoformat()


def http_error(code):
    return urllib.error.HTTPError("u", code, "x", {}, None)


class FakeApi:
    """branches: name -> tip date; open_heads/open_bases: names; prs: name -> list of PRs with that head."""
    repo, base = "o/r", "https://api.test"

    def __init__(self, branches, open_heads=(), open_bases=(), prs=None, fail_delete=(), tip="tip", ahead=1, pulls=None,
                 committer=BOT, message=f"fix\n\n(cherry picked from commit {PICK})", parents=("base",), in_trunk=(PICK,), in_release=("base",)):
        self.branches, self.tip = branches, tip
        self.committer, self.message, self.parents = committer, message, parents
        self.contained = {"trunk": in_trunk, "release": in_release}  # shas with no commit that the ref lacks
        self.ahead, self.pulls = ahead, pulls or {}  # ahead: commits the tip has that trunk lacks; pulls: number -> PR
        self.open_heads, self.open_bases = set(open_heads), set(open_bases)
        self.prs, self.fail_delete, self.deleted = prs or {}, dict(fail_delete), []

    def get(self, path):
        if path.endswith("/repos/o/r"):
            return {"default_branch": "trunk"}
        if path.startswith("pulls?state=open&head=o:"):
            return [{}] if path.split("o:", 1)[1] in self.open_heads else []
        if path.startswith("pulls?state=open&base="):
            return [{}] if path.split("base=", 1)[1] in self.open_bases else []
        if path.startswith("compare/"):
            ref, sha = path.split("compare/", 1)[1].split("?")[0].split("...")
            if sha in self.contained[ref]:
                return {"ahead_by": 0}
            if ref != "trunk" or sha != self.tip:
                return {"ahead_by": 1}
            if isinstance(self.ahead, int):
                return {"ahead_by": self.ahead}
            raise http_error(self.ahead.code)
        if path.startswith("pulls/"):
            number = int(path.split("/")[1])
            if number not in self.pulls:
                raise http_error(404)
            return self.pulls[number]
        name = path.split("branches/", 1)[1]
        if name not in self.branches:
            raise http_error(404)
        return {"commit": {"sha": self.tip, "parents": [{"sha": p} for p in self.parents],
                           "commit": {"committer": {**self.committer, "date": self.branches[name]}, "message": self.message}}}

    def paginate(self, path):
        if path.startswith("pulls?state=open"):
            return self.get(path)
        if path == "branches":
            return [{"name": n} for n in self.branches]
        return self.prs.get(path.split("o:", 1)[1], [])

    def delete(self, path):
        name = path.split("heads/", 1)[1]
        if name in self.fail_delete:
            raise http_error(self.fail_delete[name])
        self.deleted.append(name)


def closed(number=1, merged=None, sha="tip"):
    return {"number": number, "state": "closed", "merged_at": merged, "head": {"sha": sha}}


def run(api, listed=(), stale=False, merged=False, dry_run=False):
    out = io.StringIO()
    result = bc.run(over(api), list(listed), stale, merged, dry_run, out, now=NOW)
    return result, out.getvalue()


class Rules(unittest.TestCase):
    def check(self, name, listed=True, stale=False, merged=False, **kw):
        api = FakeApi({name: OLD, "trunk": OLD}, **kw)
        return bc.Cleanup(over(api), stale, merged, now=NOW).check(name, listed)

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
        for name in ("rc/1.0", "batch/x", "dependabot/pip/x"):
            self.assertEqual(self.check(name, listed=False, stale=True, prs={name: [closed()]})[0], None)
            self.assertEqual(self.check(name)[0], "listed")
            self.assertEqual(self.check(name, open_heads=[name])[1], "head or base of an open PR")

    def test_tip_newer_than_24h_is_skipped_and_missing_branch_is_gone(self):
        api = FakeApi({"x": NEW})
        self.assertEqual(bc.Cleanup(over(api), False, False, now=NOW).check("x", True)[1], bc.TOO_NEW)
        self.assertEqual(bc.Cleanup(over(api), False, False, now=NOW).check("y", True)[1], "branch is already gone")

    def test_stale_means_latest_pr_closed_unmerged(self):
        self.assertEqual(self.check("x", False, True, prs={"x": [closed(3)]}), ("PR #3 was closed unmerged", None))
        self.assertEqual(self.check("x", False, True, prs={"x": [closed(3, "2026-01-01T00:00:00Z")]})[1], bc.NO_RULE)
        self.assertEqual(self.check("x", False, True, prs={"x": [closed(2), closed(3, "2026-01-01T00:00:00Z")]})[1], bc.NO_RULE)
        self.assertEqual(self.check("x", False, True, prs={"x": [closed(2, "2026-01-01T00:00:00Z"), closed(3)]})[0], "PR #3 was closed unmerged")
        self.assertEqual(self.check("x", False, True)[1], bc.NO_RULE)
        self.assertEqual(self.check("x", False, False, prs={"x": [closed()]})[1], bc.NO_RULE)

    def test_merged_branch_is_deletable_only_while_the_tip_is_the_pr_head(self):
        pr = closed(4, "2026-01-01T00:00:00Z")
        self.assertEqual(self.check("x", False, merged=True, prs={"x": [pr]}), ("PR #4 was merged", None))
        self.assertEqual(self.check("x", False, merged=True, prs={"x": [pr]}, tip="later")[1], bc.MOVED_ON)
        self.assertEqual(self.check("x", False, merged=False, prs={"x": [pr]})[1], bc.NO_RULE)
        self.assertEqual(self.check("x", False, merged=True, prs={"x": [closed(4)]})[1], bc.NO_RULE)

    def test_merged_branch_with_an_open_pr_or_a_fresh_tip_is_skipped(self):
        pr = closed(4, "2026-01-01T00:00:00Z")
        self.assertEqual(self.check("x", False, merged=True, prs={"x": [pr]}, open_heads=["x"])[1], "head or base of an open PR")
        api = FakeApi({"x": NEW}, prs={"x": [pr]})
        self.assertEqual(bc.Cleanup(over(api), False, True, now=NOW).check("x", False)[1], bc.TOO_NEW)


class UnknownHost(unittest.TestCase):
    def test_is_a_plain_error(self):
        out = io.StringIO()
        self.assertEqual(bc.main({"BOTVAERK_FORGE": "githbu"}, out), 2)
        self.assertIn("error: unknown forge 'githbu'", out.getvalue())


class Leftovers(unittest.TestCase):
    MERGED = "2026-01-01T00:00:00Z"

    def check(self, name, date=OLD, merged=True, **kw):
        api = FakeApi({name: date}, **kw)
        return bc.Cleanup(over(api), False, merged, now=NOW).check(name, False)

    def test_tip_already_in_the_default_branch_is_deletable(self):
        self.assertEqual(self.check("x", ahead=0), ("tip is already in trunk", None))
        self.assertEqual(self.check("x", ahead=0, prs={"x": [closed(1, self.MERGED, "old")]})[0], "tip is already in trunk")
        self.assertEqual(self.check("x", ahead=0, merged=False)[1], bc.NO_RULE)
        self.assertEqual(self.check("x", ahead=1)[1], bc.NO_RULE)
        self.assertEqual(self.check("x", ahead=http_error(404))[1], bc.NO_RULE)  # no common history
        with self.assertRaises(ForgeError):
            self.check("x", ahead=http_error(500))

    def test_contained_branch_keeps_the_safety_rules(self):
        self.assertEqual(self.check("x", NEW, ahead=0)[1], bc.TOO_NEW)
        self.assertEqual(self.check("x", ahead=0, open_heads=["x"])[1], "head or base of an open PR")
        self.assertEqual(self.check("x", ahead=0, open_bases=["x"])[1], "head or base of an open PR")
        for name in ("main", "release", "test", "next", "trunk"):
            self.assertEqual(self.check(name, ahead=0)[1], "protected branch name")
        self.assertEqual(self.check("rc/1", ahead=0)[1], bc.UNLISTED)

    def test_bot_owned_branches_are_never_taken(self):
        for name in ("releases/2026-12-01", "merge-bot/queue-waiting/trunk", "main-test/3", "trunk-test/3-4"):
            self.assertEqual(self.check(name, ahead=0)[1], bc.NO_RULE, name)

    def pulls(self, merged_at=MERGED, base="trunk"):
        return {5: {"merged_at": merged_at, "base": {"ref": base}}}

    def test_untouched_hotfix_branch_of_a_merged_pr(self):
        self.assertEqual(self.check("hotfix/5", pulls=self.pulls()), ("untouched hotfix cherry-pick of merged PR #5", None))
        self.assertEqual(self.check("hotfix/5", NEW, pulls=self.pulls())[1], bc.TOO_NEW)
        self.assertEqual(self.check("hotfix/5", merged=False, pulls=self.pulls())[1], bc.NO_RULE)
        self.assertEqual(self.check("hotfix/5-7", pulls=self.pulls())[1], bc.NO_RULE)
        for pulls in (self.pulls(None), self.pulls(base="release"), {}):
            self.assertIn("not a PR merged into trunk", self.check("hotfix/5", pulls=pulls)[1])

    def test_hand_made_work_on_a_hotfix_branch_is_kept(self):
        human = {"name": "Dad", "email": "dad@example.com"}
        cases = [("github-actions[bot]", {"committer": human}),
                 ("github-actions[bot]", {"committer": {**BOT, "email": "dad@example.com"}}),
                 ("not a cherry-pick", {"message": "fix by hand"}),
                 ("not a cherry-pick", {"in_trunk": ()}),
                 ("not exactly one commit", {"parents": ("bot-pick",)}),  # a second commit on top of the pick
                 ("not exactly one commit", {"parents": ("base", "other")}),
                 ("not exactly one commit", {"in_release": ()})]
        for why, kw in cases:
            reason, got = self.check("hotfix/5", pulls=self.pulls(), **kw)
            self.assertIsNone(reason, kw)
            self.assertIn(why, got, kw)

    def test_hotfix_rule_never_overrides_commits_after_the_merge(self):
        own = {"hotfix/5": [closed(9, self.MERGED, "old")]}
        self.assertEqual(self.check("hotfix/5", pulls=self.pulls(), prs=own), (None, bc.MOVED_ON))
        api = FakeApi({"hotfix/5": NEW, "trunk": OLD}, pulls=self.pulls(), prs=own)
        (done, _, _), out = run_only(api, "hotfix/5", merged=True, min_age=timedelta(0))
        self.assertEqual((done, api.deleted), ([], []))
        self.assertIn("skipped hotfix/5: " + bc.MOVED_ON, out)

    def test_old_hand_made_hotfix_branch_is_not_deleted_and_is_listed(self):
        api = FakeApi({"hotfix/5": (NOW - timedelta(days=8)).isoformat(), "trunk": OLD}, pulls=self.pulls(),
                      committer={"name": "Dad", "email": "dad@example.com"})
        (done, _, _), out = run(api, merged=True)
        self.assertEqual((done, api.deleted), ([], []))
        self.assertIn("kept hotfix/5: hotfix branch, but the tip was not committed by github-actions[bot]", out)

    def test_old_kept_branches_without_an_open_pr_are_listed_with_the_reason(self):
        week = (NOW - timedelta(days=8)).isoformat()
        api = FakeApi({"a": week, "b": week, "c": week, "batch/x": week, "young": OLD, "open": week,
                       "releases/1": week, "trunk": week}, open_heads=["open"],
                      prs={"b": [closed(2)], "c": [closed(3, self.MERGED, "old")]})
        kept, out = {}, io.StringIO()
        bc.run(over(api), [], False, True, True, out, now=NOW, kept=kept)
        self.assertEqual(kept, {"a": "no PR, and the tip is not in trunk", "b": "PR #2 was closed unmerged, and the tip is not in trunk",
                                "batch/x": bc.UNLISTED, "c": bc.MOVED_ON})
        self.assertIn("kept a: no PR", out.getvalue())


class Run(unittest.TestCase):
    def test_deletes_listed_and_stale_and_skips_with_reasons(self):
        api = FakeApi({"a": OLD, "b": OLD, "c": NEW, "keep": OLD, "trunk": OLD},
                      prs={"b": [closed(5)], "keep": [closed(6, "2026-01-01T00:00:00Z")]})
        (done, skipped, errors), out = run(api, ["a", "c", "gone"], stale=True)
        self.assertEqual((done, skipped, errors), (["a", "b"], 2, 0))
        self.assertEqual(api.deleted, ["a", "b"])
        self.assertIn("deleted b  # PR #5 was closed unmerged", out)
        self.assertIn("skipped c: " + bc.TOO_NEW, out)
        self.assertIn("skipped gone: branch is already gone", out)
        self.assertNotIn("keep", out)
        self.assertIn("# summary: 2 deleted, 2 skipped, 0 error(s) in o/r", out)

    def test_merged_mode_deletes_merged_and_reports_moved_on_branches(self):
        pr = closed(7, "2026-01-01T00:00:00Z")
        api = FakeApi({"a": OLD, "b": OLD, "trunk": OLD}, prs={"a": [pr], "b": [closed(8, "2026-01-01T00:00:00Z", "old")]})
        (done, skipped, errors), out = run(api, merged=True)
        self.assertEqual((done, skipped, errors, api.deleted), (["a"], 1, 0, ["a"]))
        self.assertIn("deleted a  # PR #7 was merged", out)
        self.assertIn("skipped b: branch has commits after the PR was merged", out)

    def test_batch_with_merged_pr_is_skipped_in_merged_mode_and_deleted_when_listed(self):
        api = FakeApi({"batch/x": OLD, "trunk": OLD}, prs={"batch/x": [closed(3, "2026-01-01T00:00:00Z")]})
        (done, _, _), _ = run(api, merged=True)
        self.assertEqual((done, api.deleted), ([], []))
        (done, _, errors), out = run(api, ["batch/x"], merged=True)
        self.assertEqual((done, errors, api.deleted), (["batch/x"], 0, ["batch/x"]))

    def test_reason_does_not_leak_to_the_next_branch_when_check_raises(self):
        class Boom(FakeApi):
            def get(self, path):
                if path.startswith("pulls?state=open&head=o:a"):
                    raise http_error(500)
                return super().get(path)
        api = Boom({"a": OLD, "b": OLD})
        (done, _, errors), out = run(api, ["a", "b"], dry_run=True)
        self.assertEqual((done, errors), (["b"], 1))
        self.assertNotIn("a  #", out)

    def test_422_on_delete_is_gone_only_when_the_branch_is_404_afterwards(self):
        class Vanishes(FakeApi):
            def delete(self, path):
                self.branches.pop(path.split("heads/", 1)[1])
                raise http_error(422)
        api = Vanishes({"a": OLD, "b": OLD})
        (done, skipped, errors), out = run(api, ["a"])
        self.assertEqual((done, skipped, errors), ([], 1, 0))
        self.assertIn("skipped a: branch is already gone", out)
        api = FakeApi({"a": OLD, "b": OLD}, fail_delete={"a": 422})  # branch still there: a real error
        (done, skipped, errors), out = run(api, ["a", "b"])
        self.assertEqual((done, skipped, errors), (["b"], 0, 1))
        self.assertIn("error a:", out)

    def test_dry_run_deletes_nothing(self):
        api = FakeApi({"a": OLD})
        (done, _, _), out = run(api, ["a"], dry_run=True)
        self.assertEqual((done, api.deleted), (["a"], []))
        self.assertIn("would delete a  # listed", out)
        self.assertIn("# summary: 1 would be deleted", out)

    def test_api_error_is_counted_and_the_rest_continues(self):
        api = FakeApi({"a": OLD, "b": OLD}, fail_delete={"a": 500})
        (done, _, errors), out = run(api, ["a", "b"])
        self.assertEqual((done, errors, api.deleted), (["b"], 1, ["b"]))
        self.assertIn("error a:", out)


class Only(unittest.TestCase):
    MERGED = "2026-01-01T00:00:00Z"

    def test_only_picks_just_that_branch(self):
        api = FakeApi({"a": OLD, "b": OLD, "trunk": OLD}, prs={"a": [closed(1, self.MERGED)], "b": [closed(2, self.MERGED)]})
        (done, _, _), _ = run_only(api, "b", merged=True)
        self.assertEqual((done, api.deleted), (["b"], ["b"]))

    def test_only_branch_still_needs_the_merged_or_stale_rule(self):
        api = FakeApi({"a": OLD, "trunk": OLD})
        (done, skipped, _), out = run_only(api, "a", merged=True)
        self.assertEqual((done, skipped, api.deleted), ([], 1, []))
        self.assertIn("skipped a: " + bc.NO_RULE, out)

    def test_min_age_zero_deletes_a_fresh_merged_branch_with_only(self):
        api = FakeApi({"a": NEW, "trunk": OLD}, prs={"a": [closed(1, self.MERGED)]})
        (done, _, _), _ = run_only(api, "a", merged=True)
        self.assertEqual(done, [])
        (done, _, _), _ = run_only(api, "a", merged=True, min_age=timedelta(0))
        self.assertEqual((done, api.deleted), (["a"], ["a"]))

    def test_min_age_zero_keeps_the_other_safety_rules(self):
        api = FakeApi({"a": NEW, "trunk": OLD}, prs={"a": [closed(1, self.MERGED, "old")]})
        (done, _, _), out = run_only(api, "a", merged=True, min_age=timedelta(0))
        self.assertEqual(done, [])
        self.assertIn(bc.MOVED_ON, out)


def run_only(api, only, min_age=bc.FRESH, **kw):
    out = io.StringIO()
    return bc.run(over(api), [], kw.get("stale", False), kw.get("merged", False), False, out, only, min_age, now=NOW), out.getvalue()


class Main(unittest.TestCase):
    def env(self, **kw):
        return {"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t", **kw}

    def test_min_age_below_24_needs_only_and_only_excludes_branches(self):
        for env in ({"MIN_AGE_HOURS": "0"}, {"MIN_AGE_HOURS": "23.9", "BRANCHES": "a"}, {"ONLY": "a", "BRANCHES": "b"},
                    {"ONLY": "a", "MIN_AGE_HOURS": "-1"}, {"ONLY": "a", "MIN_AGE_HOURS": "soon"}, {"ONLY": "a", "MIN_AGE_HOURS": "nan"}):
            out = io.StringIO()
            self.assertEqual(bc.main(self.env(**env), out), 2, env)
            self.assertIn("::error::", out.getvalue())

    def test_only_with_a_low_min_age_reaches_run(self):
        calls = {}
        orig = bc.run
        bc.run = lambda api, listed, stale, merged, dry_run, out, only, min_age, **kw: calls.update(only=only, age=min_age) or ([], 0, 0)
        try:
            self.assertEqual(bc.main(self.env(ONLY="a", MIN_AGE_HOURS="0"), io.StringIO()), 0)
            self.assertEqual(calls, {"only": "a", "age": timedelta(0)})
            self.assertEqual(bc.main(self.env(MIN_AGE_HOURS="48"), io.StringIO()), 0)
            self.assertEqual(calls["age"], timedelta(hours=48))
        finally:
            bc.run = orig

    def test_missing_env_is_an_error(self):
        self.assertEqual(bc.main({}, io.StringIO()), 2)

    def test_dry_run_is_the_default_and_summary_lists_names(self):
        calls = {}
        orig = bc.run
        bc.run = lambda api, listed, stale, merged, dry_run, out, only, min_age, **kw: calls.update(listed=listed, stale=stale, merged=merged, dry=dry_run, only=only, age=min_age) or kw["kept"].update(old="no PR") or (["a"], 0, 0)
        try:
            summary = os.path.join(tempfile.mkdtemp(), "s.md")
            self.assertEqual(bc.main(self.env(BRANCHES="a\nb  a", GITHUB_STEP_SUMMARY=summary), io.StringIO()), 0)
            self.assertEqual(calls, {"listed": ["a", "b"], "stale": False, "merged": False, "dry": True, "only": "", "age": timedelta(hours=24)})
            self.assertIn("- `a`", open(summary).read())
            self.assertIn("- `old`: no PR", open(summary).read())
            bc.main(self.env(DRY_RUN="false", STALE="true", MERGED="true"), io.StringIO())
            self.assertEqual((calls["dry"], calls["stale"], calls["merged"]), (False, True, True))
        finally:
            bc.run = orig


class Workflow(unittest.TestCase):
    def test_reusable_only_and_least_privilege(self):
        on = WF.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
        self.assertEqual(re.findall(r"^  (\w+):", on, re.M), ["workflow_call"])
        self.assertEqual(re.findall(r"^      (\w+):$", on, re.M), ["branches", "stale", "merged", "only", "min_age_hours", "dry_run", "runs_on"])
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
