"""Offline flow tests of the `next` bot (queue, watch, sync from main) against a small stateful fake of the GitHub REST API."""
import base64
import json
import os
import re
import unittest
from unittest import mock
from datetime import datetime, timezone
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO

import botvaerk_merge_bot as bot
from botvaerk_next import common, plan, sync_main, tested_merge, watch

REPO = "o/r"
ENV = {"INPUT_BASE": "next", "INPUT_PR_CHECKS": "gate", "INPUT_TESTED_CHECKS": "checks",
       "INPUT_CHECK_WORKFLOWS": "checks.yml", "INPUT_FLAKE_FILE": ".botvaerk/flakes.txt"}


def cfg(**env):
    c = common.load_cfg({**ENV, **{"INPUT_" + k.upper(): str(v) for k, v in env.items()}})
    now = [0]
    c["clock"], c["sleep"] = (lambda: now[0]), (lambda s: now.__setitem__(0, now[0] + s))
    c["now"] = lambda: datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)   # run timestamps below are relative to it
    return c


BOT_USER = {"login": "github-actions[bot]", "type": "Bot"}


class FakeGh:
    """next + open PRs. A PR in `bad` makes the `checks` job red on any commit that contains it."""

    def __init__(self, prs=(3, 5, 8), bad=(), conflict=()):
        self.repo = REPO
        self.base_sha, self.branches, self.contains = "base0", {"next": "base0", "main": "main0"}, {"base0": set()}
        self.prs = {n: {"number": n, "state": "open", "draft": False, "mergeable": True, "created_at": f"2026-01-0{n}",
                        "labels": [{"name": "merge:ready"}], "base": {"ref": "next", "repo": {"full_name": REPO}},
                        "head": {"sha": f"h{n}", "ref": f"claude/feat-{n}-x", "repo": {"full_name": REPO}}} for n in prs}
        self.bad, self.conflict, self.runs, self.calls, self.n = set(bad), set(conflict), {}, [], 0
        self.flakes, self.attempt, self.commits, self.compare = "", 1, {}, {"status": "identical"}
        self.sync_conflict, self.issues, self.workflows_409 = False, [], False
        self.origin, self.tipbase, self.messages, self.auto_merged = {}, {}, [], True
        self.pending, self.always_422, self.trees, self.fail = {}, False, {}, {}   # fail: write path -> HTTP status
        self.files = {}   # PR number -> changed file names (default: src/a.py)

    def writes(self, method=None):
        return [c for c in self.calls if c[0] != "GET" and (method is None or c[0] == method)]

    def sha(self, label):
        self.n += 1
        return f"{label}{self.n}"

    def paged(self, path, key=None):
        data = self.request("GET", path)
        return data.get(key, []) if key else data

    def get(self, path):
        return self.request("GET", path)

    def add_run(self, sha, branch, checks_ok, attempt=1, created=None):
        rid = self.sha("run")
        self.runs.setdefault(sha, []).append(({"id": rid, "workflow_id": 1, "run_number": self.n, "status": "completed",
            "conclusion": "success" if checks_ok else "failure", "event": "workflow_dispatch", "head_branch": branch,
            "pull_requests": [], "head_repository": {"full_name": REPO}, "run_attempt": attempt, "path": ".github/workflows/checks.yml",
            "actor": {"login": bot.BOT_LOGIN}, "triggering_actor": {"login": bot.BOT_LOGIN}, "created_at": created or f"t{self.n}"},
            {"name": "checks", "status": "completed", "conclusion": "success" if checks_ok else "failure"}))

    def request(self, method, path, body=None):
        self.calls.append((method, path, body))
        p = path.split("?")[0].replace(f"/repos/{REPO}", "")
        if method != "GET" and p in self.fail:
            raise bot.ApiError(self.fail[p], "refused")
        if (method, p) == ("GET", ""):
            return {"default_branch": "main"}
        if method == "GET" and p == "/pulls":
            return [dict(pr) for pr in self.prs.values() if pr["state"] == "open"]
        if m := re.fullmatch(r"/pulls/(\d+)", p):
            if method == "PATCH":
                self.prs[int(m[1])]["state"] = body["state"]
                return {}
            n = int(m[1])
            if n in self.pending:   # GitHub marks the PR merged a few reads after the ref update
                self.pending[n] -= 1
                if self.pending[n] <= 0:
                    self.prs[n].update(state="closed", merged=True)
                    del self.pending[n]
            return dict(self.prs[n])
        if method == "GET" and (m := re.fullmatch(r"/pulls/(\d+)/files", p)):
            return [{"filename": f} for f in self.files.get(int(m[1]), ["src/a.py"])]
        if method == "GET" and p == "/actions/runs":
            sha = path.split("head_sha=")[1].split("&")[0]
            if sha.startswith("h"):   # PR heads: the gate passed
                n = int(sha[1:])
                return {"workflow_runs": [{"id": f"g{n}", "workflow_id": 9, "run_number": 1, "status": "completed",
                        "event": "pull_request", "pull_requests": [{"number": n}], "head_branch": f"claude/feat-{n}-x",
                        "head_repository": {"full_name": REPO}}]}
            return {"workflow_runs": [r for r, _ in self.runs.get(sha, [])]}
        if m := re.fullmatch(r"/actions/runs/(\w+)/jobs", p):
            if m[1].startswith("g"):
                return {"jobs": [{"name": "gate", "status": "completed", "conclusion": "success"}]}
            return {"jobs": [j for rs in self.runs.values() for r, j in rs if r["id"] == m[1]]}
        if m := re.fullmatch(r"/git/ref/heads/(.+)", p):
            return {"object": {"sha": self.branches[m[1]]}}
        if (method, p) == ("POST", "/git/refs"):
            name = body["ref"].removeprefix("refs/heads/")
            self.branches[name], self.contains[name] = body["sha"], set(self.contains.get(body["sha"], set()))
            self.origin[name] = body["sha"]
            return {}
        if (method, p) == ("POST", "/merges") and body["head"] == "main0":
            if self.workflows_409:
                raise bot.ApiError(409, "refusing to allow a GitHub App to create or update workflow "
                                        "`.github/workflows/x.yml` without `workflows` permission")
            if self.sync_conflict:
                raise bot.ApiError(409, "Merge conflict")
            self.branches[body["base"]] = "sync1"
            return {"sha": "sync1"}
        if (method, p) == ("GET", "/issues"):
            return list(self.issues)
        if (method, p) == ("POST", "/issues"):
            self.issues.append({"number": 77, "title": body["title"], "body": body.get("body"), "user": BOT_USER,
                                "labels": body.get("labels")})
            return {"number": 77}
        if m := re.fullmatch(r"/issues/(\d+)/comments", p):
            issue = next((i for i in self.issues if i["number"] == int(m[1])), None)
            if method == "GET":
                return [b if isinstance(b, dict) else {"body": b, "user": BOT_USER} for b in (issue or {}).get("comments", [])]
            if issue is not None:
                issue.setdefault("comments", []).append(body["body"])
            return {}
        if (method, p) == ("POST", "/merges"):
            n = int(body["head"][1:])
            if n in self.conflict:
                raise bot.ApiError(409, "conflict")
            tip = self.sha("t")
            self.branches[body["base"]] = tip
            self.contains[body["base"]].add(n)
            self.contains[tip] = set(self.contains[body["base"]])
            self.tipbase[tip] = self.origin[body["base"]]
            self.messages.append(body["commit_message"])
            return {"sha": tip}
        if method == "DELETE" and p.startswith("/git/refs/heads/"):
            self.branches.pop(p.removeprefix("/git/refs/heads/"), None)
            return {}
        if method == "GET" and p.startswith("/git/matching-refs/heads/"):
            return [{"ref": f"refs/heads/{b}"} for b in self.branches if b.startswith(p.removeprefix("/git/matching-refs/heads/"))]
        if (method, p) == ("POST", "/actions/workflows/checks.yml/dispatches"):
            sha = self.branches[body["ref"]]
            self.add_run(sha, body["ref"], not (self.contains.get(sha, set()) & self.bad))
            return {}
        if m := re.fullmatch(r"/issues/(\d+)/labels/merge%3Aready", p):
            self.prs[int(m[1])]["labels"] = []
            return {}
        if method == "POST" and p.endswith("/comments") or p.endswith("/labels") or p.startswith("/issues/"):
            return {}
        if method == "POST" and re.fullmatch(r"/actions/runs/\w+/rerun-failed-jobs", p):
            return {}
        if re.fullmatch(r"/contents/.+", p):
            if not self.flakes:
                raise bot.ApiError(404, "missing")
            return {"content": base64.b64encode(self.flakes.encode()).decode()}
        if m := re.fullmatch(r"/commits/(\w+)", p):
            return dict(self.commits[m[1]], sha=m[1]) if m[1] in self.commits else {"commit": {"message": "x", "tree": {"sha": "t-" + m[1]}}, "parents": []}
        if method == "GET" and (m := re.fullmatch(r"/git/trees/([\w-]+)", p)):
            ents = {f: (v if isinstance(v, tuple) else ("100644", v)) for f, v in self.trees[m[1]].items()}
            return {"tree": [{"path": f, "mode": md, "type": "commit" if md == "160000" else "blob", "sha": v}
                             for f, (md, v) in ents.items()]}
        if (method, p) == ("POST", "/git/trees"):
            return {"sha": "newtree"}
        if method == "POST" and p == "/git/commits":
            return {"sha": "revert1"}
        if method == "PATCH" and p.startswith("/git/refs/heads/"):
            ref, sha = p.removeprefix("/git/refs/heads/"), body["sha"]
            if self.always_422 or body["force"] or (sha in self.tipbase and self.tipbase[sha] != self.branches[ref]):
                raise bot.ApiError(422, "Update is not a fast forward")
            self.branches[ref] = sha
            if sha in self.contains:
                self.contains[ref] = set(self.contains[sha])
                for n in self.contains[sha] if self.auto_merged else ():
                    if self.auto_merged is True:
                        self.prs[n].update(state="closed", merged=True)
                    else:   # an int: merged only after that many reads of the PR
                        self.pending[n] = self.auto_merged
            return {}
        if p.startswith("/compare/"):
            return self.compare
        raise bot.ApiError(404, f"no fake route for {method} {path}")


def only_issue(test, gh):
    """A report changes nothing but opens the one issue `next is red: <sha>` (and exit 0 is the signal)."""
    test.assertEqual([c[:2] for c in gh.writes()], [("POST", "/repos/o/r/issues")])
    test.assertTrue(gh.issues[0]["title"].startswith("next is red: "))
    test.assertEqual(gh.issues[0]["labels"], ["next-red"])


def run_queue(gh, **env):
    out = StringIO()
    with redirect_stdout(out), redirect_stderr(StringIO()):
        return tested_merge.run(gh, cfg(**env), False)


class ConfigTest(unittest.TestCase):
    def test_base_must_be_an_integration_branch(self):
        for base in ("main", "release", "", "a b", "-x"):
            with self.assertRaises(ValueError):
                common.load_cfg({**ENV, "INPUT_BASE": base})

    def test_numbers_and_workflow_names_are_validated(self):
        for key, value in (("INPUT_GROUP_SIZE", "x"), ("INPUT_GROUP_SIZE", "0"), ("INPUT_CHECK_WORKFLOWS", "../a.yml")):
            with self.assertRaises(ValueError):
                common.load_cfg({**ENV, key: value})
        self.assertEqual(common.load_cfg(ENV)["group_size"], 1)


class TrunkTest(unittest.TestCase):
    def trunk_gh(self, **kw):
        gh = FakeGh(**kw)
        gh.branches = {"main": "base0"}
        for pr in gh.prs.values():
            pr["base"]["ref"] = "main"
        gh.compare = {"status": "diverged"}   # would be synced on `next`
        return gh

    def test_trunk_input_is_validated_and_main_needs_it(self):
        self.assertFalse(cfg()["trunk"])
        self.assertEqual(cfg(base="main", trunk="true")["test_prefix"], "main-test/")
        self.assertEqual(cfg()["test_prefix"], "next-test/")
        for env in ({"INPUT_BASE": "main"}, {"INPUT_BASE": "main", "INPUT_TRUNK": "false"},
                    {"INPUT_BASE": "release", "INPUT_TRUNK": "true"}, {"INPUT_BASE": "main", "INPUT_TRUNK": "yes"}):
            with self.assertRaises(ValueError):
                common.load_cfg({**ENV, **env})

    def test_the_queue_lands_on_main_without_sync_and_through_main_test(self):
        gh = self.trunk_gh(prs=(3,))
        rows = run_queue(gh, base="main", trunk="true")
        self.assertEqual([r["decision"] for r in rows], ["merged"])
        self.assertEqual([c for c in gh.calls if c[1].endswith("/merges") and c[2]["base"] == "main"], [])   # no main sync, in any call
        self.assertEqual([c[2]["base"] for c in gh.calls if c[1].endswith("/merges")], ["main-test/3"])   # only the test merge
        self.assertTrue(any(c[1] == "/repos/o/r/git/refs" and c[2]["ref"] == "refs/heads/main-test/3" for c in gh.writes("POST")))
        self.assertTrue(any(c[0] == "PATCH" and c[1].endswith("/git/refs/heads/main") for c in gh.writes()))
        self.assertNotIn("main-test/3", gh.branches)

    def test_the_test_prefix_is_next_test_without_trunk_whatever_the_base(self):
        self.assertEqual(cfg(base="staging")["test_prefix"], "next-test/")
        self.assertEqual(cfg(base="staging", trunk="true")["test_prefix"], "staging-test/")

    def test_a_base_that_is_not_a_safe_ref_name_is_refused(self):
        for base in ("a/../b", "main-test/../x", "x.lock", "a/b.lock"):
            for trunk in ("false", "true"):
                with self.assertRaises(ValueError, msg=base):
                    common.load_cfg({**ENV, "INPUT_BASE": base, "INPUT_TRUNK": trunk})

    def test_a_protected_path_pr_is_refused_by_evaluate_and_in_a_queue_run_and_main_is_untouched(self):
        for path in (".github/workflows/x.yml", "toolkit/botvaerk_merge_bot.py", ".botvaerk/config.json"):
            gh = self.trunk_gh(prs=(3,))
            gh.files = {3: ["src/a.py", path]}
            decision, reasons = bot.evaluate(gh, gh.prs[3], {"target_branches": ["main"], "required_checks": ["gate"],
                                                             "protected_paths": [], "accept_dispatch_runs": True,
                                                             "sleep": lambda s: None, "allow_trunk": True})
            self.assertEqual(decision, "refuse", path)
            self.assertTrue(any("decide how PRs are judged" in r for r in reasons), reasons)
            gh = self.trunk_gh(prs=(3,))
            gh.files = {3: [path]}
            rows = run_queue(gh, base="main", trunk="true")
            self.assertEqual([r["decision"] for r in rows], ["refuse"], path)
            self.assertEqual([c for c in gh.writes() if c[0] == "PATCH" and c[1].endswith("/heads/main")], [])
            self.assertEqual([c for c in gh.writes("POST") if c[1].endswith("/merges")], [])
            self.assertEqual(gh.branches["main"], "base0")

    def test_the_default_branch_stays_refused_without_allow_trunk(self):
        gh = self.trunk_gh(prs=(3,))
        decision, _ = bot.evaluate(gh, gh.prs[3], {"target_branches": ["main"], "required_checks": ["gate"],
                                                   "protected_paths": [], "accept_dispatch_runs": True, "sleep": lambda s: None})
        self.assertEqual(decision, "refuse")

    def red_main(self, attempt=1):
        gh = self.trunk_gh(prs=())
        gh.branches["main"] = "m1"
        gh.add_run("m1", "main", False, attempt)
        gh.commits = {"m1": {"commit": {"message": "Merge pull request #41 from o/claude/feat-41-x"},
                             "parents": [{"sha": "p1"}, {"sha": "p2"}]},
                      "p1": {"commit": {"message": "x", "tree": {"sha": "tree-before"}}, "parents": []}}
        return gh

    def watch_main(self, gh):
        with redirect_stdout(StringIO()):
            return watch.run(gh, cfg(base="main", trunk="true"), False)

    def test_the_watch_on_main_reruns_once_then_reverts_with_a_normal_commit(self):
        gh = self.red_main(attempt=1)
        self.assertEqual(self.watch_main(gh)["decision"], "rerun")
        self.assertEqual([c[1] for c in gh.writes()], ["/repos/o/r/actions/runs/" + gh.runs["m1"][0][0]["id"] + "/rerun-failed-jobs"])
        gh = self.red_main(attempt=2)
        row = self.watch_main(gh)
        self.assertEqual((row["decision"], row["pr"]), ("revert", 41))
        commit = next(c for c in gh.calls if c[0] == "POST" and c[1].endswith("/git/commits"))
        self.assertEqual((commit[2]["tree"], commit[2]["parents"]), ("tree-before", ["m1"]))
        ref = next(c for c in gh.calls if c[0] == "PATCH")
        self.assertTrue(ref[1].endswith("/git/refs/heads/main"))
        self.assertEqual(ref[2], {"sha": "revert1", "force": False})
        posts = gh.writes("POST")
        self.assertIn("/repos/o/r/issues/41/comments", [c[1] for c in posts])
        self.assertIn({"labels": ["next:reverted"]}, [c[2] for c in posts])
        self.assertTrue(any(c[1].endswith("/dispatches") for c in posts))
        self.assertEqual([c for c in gh.calls if c[1].endswith("/merges")], [])

    def test_an_owner_squash_commit_on_main_is_reported_not_reverted(self):
        gh = self.red_main(attempt=2)
        gh.commits["m1"] = {"commit": {"message": "Fix the thing (#41)"}, "parents": [{"sha": "p1"}]}
        row = self.watch_main(gh)
        self.assertEqual(row["decision"], "report")
        self.assertEqual([c for c in gh.writes() if c[0] == "PATCH" or c[1].endswith("/git/commits")], [])
        self.assertEqual(gh.branches["main"], "m1")

    def test_trunk_skips_the_release_pr_freeze(self):
        gh = self.trunk_gh(prs=(3,))
        self.assertIsNone(tested_merge.release_pr(gh, cfg(base="main", trunk="true")))
        self.assertEqual([c for c in gh.calls if "head=" in c[1]], [])

    def test_sync_does_nothing_in_trunk_mode(self):
        gh = self.trunk_gh(prs=())
        self.assertEqual(sync_main.run(gh, cfg(base="main", trunk="true"), False)["decision"], "skip")
        self.assertEqual(watch.sync_row(gh, cfg(base="main", trunk="true"), False), None)
        self.assertFalse(gh.writes())

    def test_stale_main_test_branches_are_removed(self):
        gh = self.trunk_gh(prs=())
        gh.branches["main-test/old"] = "x"
        run_queue(gh, base="main", trunk="true")
        self.assertNotIn("main-test/old", gh.branches)


class TrunkCloseIssuesTest(unittest.TestCase):
    """A ref update closes no issues by itself: the trunk queue closes the ones the landed PR names."""

    def gh(self, body="Closes #9", head_moves=False, **kw):
        gh = FakeGh(prs=(3,))
        gh.branches = {"main": "base0"}
        gh.prs[3]["base"]["ref"] = "main"
        gh.prs[3]["body"] = body
        gh.issue_state = {9: {"state": "open"}, 10: {"state": "closed"}, 11: {"state": "open", "pull_request": {"url": "x"}}}
        gh.head_moves = head_moves
        real = gh.request

        def request(method, path, b=None):
            p = path.replace(f"/repos/{REPO}", "")
            if method == "GET" and (m := re.fullmatch(r"/issues/(\d+)", p)):
                gh.calls.append((method, path, b))
                if int(m[1]) not in gh.issue_state:
                    raise bot.ApiError(404, "not found")
                return gh.issue_state[int(m[1])]
            if method == "PATCH" and re.fullmatch(r"/issues/\d+", p):
                if gh.fail.get(p):
                    gh.calls.append((method, path, b))
                    raise bot.ApiError(gh.fail[p], "refused")
                gh.issue_state[int(p.rsplit("/", 1)[1])]["state"] = b["state"]
            out = real(method, path, b)
            if gh.head_moves and method == "PATCH" and "/git/refs/heads/" in p:
                gh.prs[3].update(merged=False, state="open", head={**gh.prs[3]["head"], "sha": "moved"})
            return out
        gh.request = request
        return gh

    def run_trunk(self, gh):
        return run_queue(gh, base="main", trunk="true")

    def test_ac1_the_named_issue_is_closed_as_completed_with_a_comment_linking_the_pr(self):
        gh = self.gh()
        self.assertEqual([r["decision"] for r in self.run_trunk(gh)], ["merged"])
        self.assertEqual(gh.issue_state[9]["state"], "closed")
        patch = next(c for c in gh.writes("PATCH") if c[1].endswith("/issues/9"))
        self.assertEqual(patch[2], {"state": "closed", "state_reason": "completed"})
        comment = next(c for c in gh.writes("POST") if c[1].endswith("/issues/9/comments"))
        self.assertIn("https://github.com/o/r/pull/3", comment[2]["body"])

    def test_ac1_a_pr_closed_by_the_bot_because_github_did_not_mark_it_merged_closes_its_issues_too(self):
        gh = self.gh()
        gh.auto_merged = False
        self.run_trunk(gh)
        self.assertEqual(gh.issue_state[9]["state"], "closed")

    def test_without_trunk_nothing_is_closed(self):
        gh = self.gh()
        gh.branches, gh.prs[3]["base"]["ref"] = {"next": "base0", "main": "main0"}, "next"
        run_queue(gh)
        self.assertEqual(gh.issue_state[9]["state"], "open")

    def test_ac2_closed_pr_and_missing_issues_are_skipped_and_land_still_returns_the_prs(self):
        gh = self.gh(body="Closes #10\nFixes #11\nResolves #12\nCloses #9")
        self.assertEqual([r["decision"] for r in self.run_trunk(gh)], ["merged"])
        written = [c[1] for c in gh.writes() if "/issues/" in c[1]]
        self.assertTrue(all(w.endswith("/issues/9") or w.endswith("/issues/9/comments") for w in written), written)
        self.assertEqual(gh.issue_state[9]["state"], "closed")

    def test_ac3_a_pr_left_open_because_its_head_moved_closes_nothing(self):
        gh = self.gh(head_moves=True)
        gh.auto_merged = False
        self.run_trunk(gh)
        self.assertEqual(gh.issue_state[9]["state"], "open")
        self.assertFalse([c for c in gh.writes() if c[1].endswith("/issues/9") or c[1].endswith("/issues/9/comments")])

    def test_ac4_a_close_failure_only_warns_and_the_pr_is_still_merged(self):
        gh = self.gh()
        gh.fail["/issues/9"] = 500
        err = StringIO()
        with redirect_stderr(err), redirect_stdout(StringIO()):
            rows = tested_merge.run(gh, cfg(base="main", trunk="true"), False)
        self.assertEqual([r["decision"] for r in rows], ["merged"])
        self.assertIn("closing issue #9 failed", err.getvalue())


class QueueTest(unittest.TestCase):
    def merged(self, rows):
        return [r["pr"] for r in rows if r["decision"] == "merged"]

    def test_green_prs_land_one_by_one_oldest_first_and_the_temp_branch_is_deleted(self):
        gh = FakeGh()
        rows = run_queue(gh)
        self.assertEqual(self.merged(rows), [3, 5, 8])
        self.assertFalse(gh.writes("PUT"), "the PR merge API is never used: it could merge onto a moved base")
        self.assertEqual([b for b in gh.branches if b.startswith("next-test/")], [])
        self.assertTrue(all(c[1] != "/repos/o/r/git/refs" or c[2]["ref"].startswith("refs/heads/next-test/")
                            for c in gh.writes("POST")))
        self.assertEqual(len(gh.writes("PATCH")), 3)
        self.assertTrue(all(c[1] == "/repos/o/r/git/refs/heads/next" and c[2]["force"] is False for c in gh.writes("PATCH")))

    def test_the_landed_commit_is_the_tested_tip_with_githubs_merge_message(self):
        gh = FakeGh(prs=(3, 5))
        run_queue(gh, group_size=2)
        tested = [c[2]["head"] for c in gh.writes("POST") if c[1].endswith("/merges")]
        self.assertEqual(tested, ["h3", "h5"])
        self.assertEqual([m.splitlines()[0] for m in gh.messages],
                         ["Merge pull request #3 from o/claude/feat-3-x", "Merge pull request #5 from o/claude/feat-5-x"])
        self.assertTrue(all(m.endswith("Next-group: 3,5") for m in gh.messages))
        self.assertEqual(plan.revert_target({"commit": {"message": gh.messages[1]}, "parents": [1, 2]}), (5, ""))
        patch, = gh.writes("PATCH")
        runs_on = [sha for sha, rs in gh.runs.items() if rs and rs[0][0]["head_branch"] == "next-test/3-5"]
        self.assertEqual([patch[2]["sha"]], runs_on)   # base was advanced to the sha the checks ran on

    def test_prs_github_did_not_mark_merged_are_commented_and_closed(self):
        gh = FakeGh(prs=(3,))
        gh.auto_merged = False
        self.assertEqual(self.merged(run_queue(gh)), [3])
        self.assertEqual(gh.prs[3]["state"], "closed")
        self.assertTrue(any(c[1].endswith("/issues/3/comments") and "closes it" in c[2]["body"] for c in gh.writes("POST")))

    def test_a_pr_marked_merged_late_is_not_closed(self):
        gh = FakeGh(prs=(3,))
        gh.auto_merged = 4   # GitHub shows merged:false on the first reads
        self.assertEqual(self.merged(run_queue(gh)), [3])
        self.assertTrue(gh.prs[3]["merged"])
        self.assertFalse([c for c in gh.writes("PATCH") if "/pulls/" in c[1]])
        self.assertFalse([c for c in gh.writes("POST") if c[1].endswith("/issues/3/comments")])

    def test_a_pr_with_new_commits_after_landing_is_only_commented(self):
        gh = FakeGh(prs=(3,))
        gh.auto_merged = False
        inner = gh.request

        def request(method, path, body=None):
            if method == "PATCH" and "/git/refs/" in path:
                gh.prs[3]["head"] = {**gh.prs[3]["head"], "sha": "h30"}
            return inner(method, path, body)
        gh.request = request
        self.assertEqual(self.merged(run_queue(gh)), [3])
        self.assertEqual(gh.prs[3]["state"], "open")
        self.assertFalse([c for c in gh.writes("PATCH") if "/pulls/" in c[1]])
        self.assertTrue([c for c in gh.writes("POST") if c[1].endswith("/issues/3/comments")])

    def test_422_without_a_moved_base_is_an_error_row_and_exit_1(self):
        gh = FakeGh(prs=(3,))
        gh.always_422 = True
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = tested_merge.main(gh, cfg(), False)
        self.assertEqual(code, 1)
        self.assertIn('"decision": "error"', out.getvalue())
        self.assertEqual(gh.prs[3]["state"], "open")

    def test_merged_prs_are_not_closed_a_second_time(self):
        gh = FakeGh(prs=(3,))
        run_queue(gh)
        self.assertFalse([c for c in gh.writes("PATCH") if "/pulls/" in c[1]])

    def test_a_pr_that_fails_the_recheck_lands_nothing_of_its_group(self):
        gh = FakeGh(prs=(3, 5))
        inner = gh.request

        def request(method, path, body=None):
            if method == "POST" and path.endswith("/dispatches"):
                gh.prs[5]["head"]["sha"] = "h6"
            return inner(method, path, body)
        gh.request = request
        self.assertEqual(self.merged(run_queue(gh, group_size=2)), [])
        self.assertFalse(gh.writes("PATCH"))
        self.assertEqual(gh.branches["next"], "base0")

    def test_a_red_pr_is_refused_and_the_others_still_land(self):
        gh = FakeGh(bad={5})
        rows = run_queue(gh)
        self.assertEqual(self.merged(rows), [3, 8])
        self.assertEqual([r["pr"] for r in rows if r["decision"] == "refuse"], [5])
        self.assertTrue(any("failed" in c[2]["body"] for c in gh.writes("POST") if c[1].endswith("/5/comments")))
        self.assertTrue(any(c[0] == "DELETE" and c[1].endswith("/5/labels/merge%3Aready") for c in gh.calls))

    def test_a_red_group_is_split_into_halves(self):
        gh = FakeGh(prs=(1, 2, 3, 4), bad={3})
        rows = run_queue(gh, group_size=4)
        self.assertEqual(self.merged(rows), [1, 2, 4])
        tested = [c[2]["ref"] for c in gh.writes("POST") if c[1] == "/repos/o/r/git/refs"]
        self.assertEqual([t.removeprefix("refs/heads/next-test/") for t in tested], ["1-2-3-4", "1-2", "3-4", "3", "4"])

    def test_a_conflict_isolates_the_conflicting_pr(self):
        gh = FakeGh(prs=(1, 2), conflict={2})
        rows = run_queue(gh, group_size=2)
        self.assertEqual(self.merged(rows), [1])
        self.assertEqual([r["pr"] for r in rows if r["decision"] == "refuse"], [2])

    def test_the_label_is_only_a_request(self):
        gh = FakeGh(prs=(3, 5))
        gh.prs[3]["labels"] = []                       # no label: not queued
        gh.request = self.with_files(gh, ".github/workflows/x.yml")
        rows = run_queue(gh)
        self.assertEqual(self.merged(rows), [])
        self.assertFalse(gh.writes("PATCH"))
        self.assertIn("5", [str(r["pr"]) for r in rows if r["decision"] == "refuse"])

    def with_files(self, gh, name):
        inner = gh.request

        def request(method, path, body=None):
            if method == "GET" and path.endswith("/files"):
                return [{"filename": name}]
            return inner(method, path, body)
        return request

    def test_a_draft_or_a_missing_gate_is_never_tested(self):
        gh = FakeGh(prs=(3,))
        gh.prs[3]["draft"] = True
        rows = run_queue(gh)
        self.assertEqual(rows[0]["decision"], "refuse")
        self.assertFalse([c for c in gh.writes("POST") if c[1].endswith("/git/refs")])

    def test_nothing_is_merged_when_next_moved_during_the_test(self):
        gh = FakeGh(prs=(3,))
        inner = gh.request

        def request(method, path, body=None):
            if method == "POST" and path.endswith("/dispatches"):
                gh.branches["next"] = "moved"
            return inner(method, path, body)
        gh.request = request
        self.assertEqual(self.merged(run_queue(gh)), [])
        self.assertEqual(gh.branches["next"], "moved")   # the atomic ref update failed, nothing was forced
        self.assertFalse([c for c in gh.writes("PATCH") if c[2]["force"]])

    def test_stale_test_branches_are_removed_first(self):
        gh = FakeGh(prs=())
        gh.branches["next-test/old"] = "x"
        run_queue(gh)
        self.assertNotIn("next-test/old", gh.branches)

    def test_the_queue_syncs_main_first_and_then_tests_on_top_of_it(self):
        gh = FakeGh(prs=(3,))
        gh.compare = {"status": "diverged"}
        self.assertEqual(self.merged(run_queue(gh)), [3])
        first = gh.writes()[0]
        self.assertEqual((first[0], first[1], first[2]["head"]), ("POST", "/repos/o/r/merges", "main0"))

    def test_a_sync_conflict_lands_nothing(self):
        gh = FakeGh(prs=(3,))
        gh.compare, gh.sync_conflict = {"status": "diverged"}, True
        rows = run_queue(gh)
        self.assertEqual([r["decision"] for r in rows], ["conflict"])
        self.assertFalse([c for c in gh.writes() if c[1].endswith("/git/refs") or "/pulls/" in c[1]])
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.assertEqual(tested_merge.main(gh, cfg(), False), 1)

    def test_an_unreadable_sync_state_lands_nothing(self):
        gh = FakeGh(prs=(3,))
        gh.compare = {"status": "weird"}
        self.assertEqual([r["decision"] for r in run_queue(gh)], ["report"])
        self.assertFalse(gh.writes())

    def test_dry_run_sends_no_write(self):
        gh = FakeGh()
        rows = tested_merge.run(gh, cfg(), True)
        self.assertEqual([r["decision"] for r in rows], ["merge"] * 3)
        self.assertFalse(gh.writes())

    def test_a_check_that_never_finishes_is_red_after_the_timeout(self):
        gh = FakeGh(prs=(3,))
        gh.add_run = lambda sha, branch, ok, attempt=1: None   # the dispatch starts nothing
        rows = run_queue(gh, timeout_minutes=1)
        self.assertEqual(rows[0]["decision"], "refuse")
        self.assertIn("did not finish", rows[0]["reasons"][0])


class WatchTest(unittest.TestCase):
    def red_next(self, attempt=1, flakes=""):
        gh = FakeGh(prs=())
        gh.branches["next"] = "m1"
        gh.add_run("m1", "next", False, attempt)
        gh.flakes = flakes
        gh.commits = {"m1": {"commit": {"message": "Merge pull request #41 from o/claude/feat-41-x"},
                             "parents": [{"sha": "p1"}, {"sha": "p2"}]},
                      "p1": {"commit": {"message": "x", "tree": {"sha": "tree-before"}}, "parents": []}}
        return gh

    def watch(self, gh):
        with redirect_stdout(StringIO()):
            return watch.run(gh, cfg(), False)

    def test_first_red_reruns_the_failed_jobs_once(self):
        gh = self.red_next()
        self.assertEqual(self.watch(gh)["decision"], "rerun")
        self.assertEqual(len(gh.writes("POST")), 1)
        self.assertIn("rerun-failed-jobs", gh.writes("POST")[0][1])

    def test_red_after_the_rerun_is_reverted_with_a_normal_commit(self):
        gh = self.red_next(attempt=2)
        row = self.watch(gh)
        self.assertEqual((row["decision"], row["pr"]), ("revert", 41))
        commit = next(c for c in gh.calls if c[0] == "POST" and c[1].endswith("/git/commits"))
        self.assertEqual((commit[2]["tree"], commit[2]["parents"]), ("tree-before", ["m1"]))
        ref = next(c for c in gh.calls if c[0] == "PATCH")
        self.assertEqual(ref[2], {"sha": "revert1", "force": False})
        self.assertIn("/issues/41/comments", [c[1].removeprefix("/repos/o/r") for c in gh.calls if c[0] == "POST"])
        self.assertIn({"labels": ["next:reverted"]}, [c[2] for c in gh.calls if c[0] == "POST"])

    def test_the_flake_file_is_read_from_the_default_branch(self):
        gh = self.red_next(attempt=2, flakes="checks\n")
        self.watch(gh)
        reads = [c[1] for c in gh.calls if "/contents/" in c[1]]
        self.assertEqual(reads, ["/repos/o/r/contents/.botvaerk/flakes.txt?ref=main"])

    def test_the_revert_commit_gets_the_checks_dispatched_on_the_new_head(self):
        gh = self.red_next(attempt=2)
        self.watch(gh)
        order = [c[0] + " " + c[1].removeprefix("/repos/o/r") for c in gh.writes()]
        self.assertLess(order.index("PATCH /git/refs/heads/next"), order.index("POST /actions/workflows/checks.yml/dispatches"))

    def test_a_red_group_is_reverted_as_a_whole_so_no_culprit_stays(self):
        gh = self.red_next(attempt=2)
        trailer = "\n\nNext-group: 41,42,43"
        gh.commits = {
            "m1": {"commit": {"message": "Merge pull request #43 from o/b" + trailer}, "parents": [{"sha": "m2"}, {"sha": "x"}]},
            "m2": {"commit": {"message": "Merge pull request #42 from o/b" + trailer}, "parents": [{"sha": "m3"}, {"sha": "x"}]},
            "m3": {"commit": {"message": "Merge pull request #41 from o/b" + trailer}, "parents": [{"sha": "p1"}, {"sha": "x"}]},
            "p1": {"commit": {"message": "x", "tree": {"sha": "tree-before-group"}}, "parents": []}}
        row = self.watch(gh)
        self.assertEqual((row["decision"], row["prs"]), ("revert", [41, 42, 43]))
        commit = next(c for c in gh.calls if c[0] == "POST" and c[1].endswith("/git/commits"))
        self.assertEqual((commit[2]["tree"], commit[2]["parents"]), ("tree-before-group", ["m1"]))
        commented = sorted(c[1] for c in gh.writes("POST") if c[1].endswith("/comments"))
        self.assertEqual(commented, [f"/repos/o/r/issues/{n}/comments" for n in (41, 42, 43)])
        self.assertEqual(len([c for c in gh.writes("POST") if c[1].endswith("/labels")]), 3)

    def test_a_group_whose_merges_are_not_all_on_top_is_reported_not_reverted(self):
        gh = self.red_next(attempt=2)
        trailer = "\n\nNext-group: 41,43"
        gh.commits["m1"]["commit"]["message"] = "Merge pull request #43 from o/b" + trailer
        gh.commits["p1"] = {"commit": {"message": "Fix by hand"}, "parents": [{"sha": "q"}, {"sha": "x"}]}
        self.assertEqual(self.watch(gh)["decision"], "report")
        only_issue(self, gh)

    def test_known_flakes_are_never_reverted(self):
        gh = self.red_next(attempt=2, flakes="checks  # slow\n")
        self.assertEqual(self.watch(gh)["decision"], "flake")
        self.assertFalse(gh.writes())

    def test_a_head_that_is_not_a_pr_merge_is_reported_not_reverted(self):
        gh = self.red_next(attempt=2)
        gh.commits["m1"]["commit"]["message"] = "Fix by hand"
        row = self.watch(gh)
        self.assertEqual(row["decision"], "report")
        only_issue(self, gh)

    def test_green_does_nothing(self):
        gh = self.red_next()
        gh.runs["m1"] = []
        gh.add_run("m1", "next", True)
        self.assertEqual(self.watch(gh)["decision"], "ok")
        self.assertFalse(gh.writes())

    def test_a_person_dispatch_is_ignored_so_the_bot_waits(self):
        gh = self.red_next()
        gh.runs["m1"][0][0]["actor"] = {"login": "someone"}
        self.assertEqual(self.watch(gh)["decision"], "wait")


class WatchRerunAtOnceTest(unittest.TestCase):
    """#366: a first failure is re-run at once, even while another check run on the head is still going."""

    def head(self, *runs):
        """runs: (workflow file, status, conclusion or None, attempt, required job name)."""
        gh = FakeGh(prs=())
        gh.branches["next"] = "m1"
        for wf, status, conclusion, attempt, job in runs:
            gh.add_run("m1", "next", conclusion == "success", attempt)
            run, jobs = gh.runs["m1"][-1]
            run.update(status=status, conclusion=conclusion, path=f".github/workflows/{wf}")
            run["workflow_id"] = len(gh.runs["m1"])
            jobs.update(name=job, status=status, conclusion=conclusion)
        gh.commits = {"m1": {"commit": {"message": "Merge pull request #41 from o/claude/feat-41-x"},
                             "parents": [{"sha": "p1"}, {"sha": "p2"}]},
                      "p1": {"commit": {"message": "x", "tree": {"sha": "tree-before"}}, "parents": []}}
        return gh

    def reruns(self, gh):
        return [c[1].split("/")[-2] for c in gh.writes("POST") if c[1].endswith("/rerun-failed-jobs")]

    def state(self, gh):
        return common.commit_state(gh, "m1", "next", ["checks", "security"], ["checks.yml", "security.yml"])

    def run_watch(self, gh):
        c = cfg()
        c["tested_checks"] = ["checks", "security"]
        c["check_workflows"] = ["checks.yml", "security.yml"]
        with redirect_stdout(StringIO()):
            return watch.run(gh, c, False)

    def test_a_failed_run_is_re_run_while_another_run_is_still_going(self):
        gh = self.head(("security.yml", "completed", "failure", 1, "security"), ("checks.yml", "in_progress", None, 1, "checks"))
        st = self.state(gh)
        self.assertEqual((st["state"], st["rerun_now"]), ("wait", [gh.runs["m1"][0][0]["id"]]))
        row = self.run_watch(gh)
        self.assertEqual(row["decision"], "rerun")
        self.assertEqual(self.reruns(gh), [gh.runs["m1"][0][0]["id"]])
        self.assertFalse([c for c in gh.writes() if c[0] == "PATCH"])   # nothing reverted

    def test_a_run_already_re_run_is_waited_for_while_another_run_goes_on(self):
        gh = self.head(("security.yml", "completed", "failure", 2, "security"), ("checks.yml", "in_progress", None, 1, "checks"))
        self.assertEqual(self.run_watch(gh)["decision"], "wait")
        self.assertFalse(gh.writes())

    def test_a_re_run_in_flight_is_never_reverted(self):
        gh = self.head(("security.yml", "in_progress", None, 2, "security"), ("checks.yml", "completed", "failure", 2, "checks"))
        self.assertEqual(self.run_watch(gh)["decision"], "wait")
        self.assertFalse(gh.writes())

    def test_everything_finished_and_the_re_run_failed_too_is_reverted(self):
        gh = self.head(("security.yml", "completed", "failure", 2, "security"), ("checks.yml", "completed", "success", 1, "checks"))
        row = self.run_watch(gh)
        self.assertEqual((row["decision"], row["pr"]), ("revert", 41))
        self.assertEqual(self.reruns(gh), [])

    def test_two_failed_runs_are_both_re_run_in_run_id_order(self):
        gh = self.head(("security.yml", "completed", "failure", 1, "security"), ("checks.yml", "completed", "failure", 1, "checks"),
                       ("other.yml", "in_progress", None, 1, "other"))
        ids = sorted(r["id"] for r, _ in gh.runs["m1"][:2])
        gh.runs["m1"].reverse()   # the API order must not decide
        self.run_watch(gh)
        self.assertEqual(self.reruns(gh), ids)

    def test_a_failed_run_that_was_not_re_run_is_re_run_before_a_revert(self):
        gh = self.head(("security.yml", "completed", "failure", 2, "security"), ("checks.yml", "completed", "failure", 1, "checks"))
        row = self.run_watch(gh)
        self.assertEqual(row["decision"], "rerun")
        self.assertEqual(self.reruns(gh), [next(r["id"] for r, j in gh.runs["m1"] if j["name"] == "checks")])

    def test_all_finished_and_a_run_failed_outside_the_required_jobs_is_still_re_run(self):
        gh = self.head(("security.yml", "completed", "failure", 1, "lint"), ("checks.yml", "completed", "success", 1, "checks"))
        st = self.state(gh)
        self.assertEqual((st["state"], st["rerun_now"], st["failed_runs"]), ("red", [], [gh.runs["m1"][0][0]["id"]]))
        self.assertEqual(self.run_watch(gh)["decision"], "rerun")
        self.assertEqual(self.reruns(gh), [gh.runs["m1"][0][0]["id"]])

    def test_a_run_that_succeeded_with_a_skipped_required_job_is_not_re_run(self):
        gh = self.head(("security.yml", "completed", "success", 1, "security"), ("checks.yml", "in_progress", None, 1, "checks"))
        gh.runs["m1"][0][1]["conclusion"] = "skipped"
        self.assertEqual(self.state(gh)["rerun_now"], [])
        self.run_watch(gh)
        self.assertEqual(self.reruns(gh), [])

    def test_a_run_still_going_with_a_failed_required_job_is_not_re_run(self):
        gh = self.head(("security.yml", "in_progress", None, 1, "security"), ("checks.yml", "in_progress", None, 1, "checks"))
        gh.runs["m1"][0][1].update(status="completed", conclusion="failure")   # the job failed, the run goes on
        gh.runs["m1"][0][0]["conclusion"] = "failure"   # (even a run that already shows a conclusion is not picked before it completes)
        self.assertEqual(self.state(gh)["rerun_now"], [])
        self.run_watch(gh)
        self.assertEqual(self.reruns(gh), [])

    def test_runs_are_ordered_by_number_not_by_text(self):
        gh = self.head(("security.yml", "completed", "failure", 1, "security"), ("checks.yml", "completed", "failure", 1, "checks"),
                       ("other.yml", "in_progress", None, 1, "other"))
        gh.runs["m1"][0][0]["id"], gh.runs["m1"][1][0]["id"] = "9", "10"
        self.assertEqual(self.state(gh)["rerun_now"], ["9", "10"])

    def test_a_failed_job_that_is_not_required_is_not_red_and_not_re_run(self):
        gh = self.head(("security.yml", "completed", "failure", 1, "lint"), ("checks.yml", "in_progress", None, 1, "checks"))
        self.assertEqual(self.state(gh)["rerun_now"], [])
        self.assertEqual(self.run_watch(gh)["decision"], "wait")
        self.assertFalse(gh.writes())


class WatchSyncsMainTest(unittest.TestCase):
    """The scheduled watch also brings main into base (so main reaches base without PR activity), unless base is frozen."""

    def watch_main(self, status, green=True, conflict=False, dry=False):
        gh = WatchTest().red_next()
        gh.runs["m1"] = []
        gh.add_run("m1", "next", green)
        gh.compare, gh.sync_conflict = {"status": status}, conflict
        out = StringIO()
        with redirect_stdout(out), redirect_stderr(StringIO()):
            code = watch.main(gh, cfg(), dry)
        return gh, code, [json.loads(line) for line in out.getvalue().splitlines()]

    def test_green_base_behind_main_is_merged_and_checked(self):
        gh, code, rows = self.watch_main("diverged")
        self.assertEqual([r["decision"] for r in rows], ["ok", "merge"])
        self.assertEqual(code, 0)
        self.assertEqual([c[:2] for c in gh.writes()], [("POST", "/repos/o/r/merges"),
                         ("POST", "/repos/o/r/actions/workflows/checks.yml/dispatches")])
        self.assertFalse([c for c in gh.calls if c[0] == "PATCH" or (c[2] or {}).get("force")])

    def test_a_frozen_base_is_not_synced(self):
        gh, code, rows = self.watch_main("diverged", green=False)
        self.assertEqual([r["decision"] for r in rows], ["rerun"])
        self.assertFalse([c for c in gh.writes() if c[1].endswith("/merges")])

    def test_a_conflict_opens_an_issue_and_changes_nothing(self):
        gh, code, rows = self.watch_main("diverged", conflict=True)
        self.assertEqual((rows[1]["decision"], rows[1]["issue"], code), ("conflict", 77, 0))   # the issue is the signal
        self.assertEqual(gh.branches["next"], "m1")
        self.assertEqual([c[:2] for c in gh.writes()], [("POST", "/repos/o/r/merges"), ("POST", "/repos/o/r/issues")])

    def test_identical_does_nothing(self):
        gh, code, rows = self.watch_main("identical")
        self.assertEqual([r["decision"] for r in rows], ["ok", "none"])
        self.assertEqual(code, 0)
        self.assertFalse(gh.writes())

    def test_dry_run_sends_no_write(self):
        gh, code, rows = self.watch_main("diverged", dry=True)
        self.assertEqual(rows[1]["decision"], "merge")
        self.assertFalse(gh.writes())

    def test_a_lasting_conflict_comments_once_per_main_sha_and_never_fails_the_watch(self):
        gh, code, rows = self.watch_main("diverged", conflict=True)
        for _ in range(3):   # three more scheduled runs, main has not moved
            out = StringIO()
            with redirect_stdout(out), redirect_stderr(StringIO()):
                self.assertEqual(watch.main(gh, cfg(), False), 0)
        self.assertEqual(len(gh.issues), 1)
        self.assertFalse(gh.issues[0].get("comments"))   # no comment: the body already reports this main
        gh.branches["main"] = "main1"   # main moved: one new comment
        gh.request = (lambda orig: lambda m, p, b=None: orig(m, p, dict(b, head="main0") if p.endswith("/merges") else b))(gh.request)
        gh.compare = {"status": "diverged"}
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            watch.main(gh, cfg(), False)
            watch.main(gh, cfg(), False)
        self.assertEqual(len(gh.issues[0]["comments"]), 1)
        self.assertIn("main1", gh.issues[0]["comments"][0])

    def test_a_conflict_whose_issue_could_not_be_written_fails_the_watch(self):
        gh = WatchTest().red_next()
        gh.runs["m1"] = []
        gh.add_run("m1", "next", True)
        gh.compare, gh.sync_conflict, gh.fail = {"status": "diverged"}, True, {"/issues": 500}
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.assertEqual(watch.main(gh, cfg(), False), 1)

    def test_no_sync_in_a_run_that_reverted(self):
        gh = WatchTest().red_next(attempt=2)   # red after a re-run: the watch reverts
        gh.compare = {"status": "diverged"}
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            watch.main(gh, cfg(), False)
        self.assertTrue([c for c in gh.writes() if c[1].endswith("/git/commits")])
        self.assertFalse([c for c in gh.writes() if c[1].endswith("/merges")])

    def test_no_sync_in_a_run_that_dispatched_or_reran(self):
        gh, code, rows = self.watch_main("diverged", green=False)
        self.assertEqual(rows[0]["decision"], "rerun")
        self.assertFalse([c for c in gh.writes() if c[1].endswith("/merges")])

    def test_an_unchecked_fresh_landing_is_not_synced(self):
        gh = FakeGh(prs=())   # the queue just landed: a head with no bot run on it yet
        gh.branches["next"], gh.compare = "fresh", {"status": "diverged"}
        gh.commits["fresh"] = {"commit": {"message": "Merge pull request #3 from o/b",
                                          "committer": {"date": "2026-01-01T11:59:00Z"}}, "parents": [{"sha": "a"}, {"sha": "b"}]}
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.assertEqual(watch.main(gh, cfg(), False), 0)
        self.assertFalse(gh.writes())   # no dispatch (the queue does that), no sync

    def test_a_queue_landing_with_an_old_commit_date_is_not_dispatched(self):
        """The merge commit was built on next-test before the checks ran (old date); it just reached next, green there."""
        for author, message in (({"login": "github-actions[bot]"}, "Merge pull request #3 from o/b"),
                                (None, "Merge pull request #3 from o/b\n\nNext-group: 3")):
            gh = FakeGh(prs=())
            gh.branches["next"], gh.compare = "landed", {"status": "diverged"}
            gh.commits["landed"] = {"author": author, "commit": {"message": message, "committer": {"date": "2026-01-01T11:00:00Z"}},
                                    "parents": [{"sha": "a"}, {"sha": "b"}]}
            gh.add_run("landed", "next-test/3", True)
            with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                self.assertEqual(watch.main(gh, cfg(), False), 0)
            self.assertFalse(gh.writes())

    def test_a_warning_when_no_bot_run_and_no_check_workflows(self):
        gh = FakeGh(prs=())
        gh.branches["next"] = "fresh"
        gh.commits["fresh"] = {"commit": {"message": "Merge pull request #3 from o/b",
                                          "committer": {"date": "2026-01-01T11:59:00Z"}}, "parents": [{"sha": "a"}, {"sha": "b"}]}
        err = StringIO()
        with redirect_stdout(StringIO()), redirect_stderr(err):
            watch.main(gh, {**cfg(), "check_workflows": []}, False)
        self.assertIn("no check_workflows", err.getvalue())

    def test_an_old_head_with_no_bot_run_gets_checks_then_syncs_once_green(self):
        gh = FakeGh(prs=())
        gh.branches["next"], gh.compare = "old", {"status": "diverged"}
        gh.commits["old"] = {"author": {"login": "dad"}, "commit": {"message": "Merge pull request #3 from o/b",
                                        "committer": {"date": "2026-01-01T11:00:00Z"}}, "parents": [{"sha": "a"}, {"sha": "b"}]}
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            watch.main(gh, cfg(), False)
            self.assertEqual([c[1] for c in gh.writes()], ["/repos/o/r/actions/workflows/checks.yml/dispatches"])
            watch.main(gh, cfg(), False)   # the dispatched run finished green (the fake completes it at once)
        self.assertEqual([c[1] for c in gh.writes() if c[1].endswith("/merges")], ["/repos/o/r/merges"])

    def test_the_frozen_too_long_alert_is_not_repeated_by_later_runs(self):
        gh = WatchTest().red_next()
        gh.runs["m1"] = []
        gh.add_run("m1", "next", True, created="2026-01-01T09:00:00Z")
        run, job = gh.runs["m1"][0]
        run.update(status="queued", conclusion=None)
        job.update(status="queued", conclusion=None)
        gh.compare = {"status": "diverged"}
        clock = [datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)]
        c = cfg()
        c["now"] = lambda: clock[0]
        c["freeze_timeout_minutes"] = 500
        c["timeout_minutes"] = 45
        for minute in (0, 10, 20, 30):
            clock[0] = datetime(2026, 1, 1, 12, minute, tzinfo=timezone.utc)
            with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                watch.main(gh, c, False)
        self.assertEqual(len(gh.issues), 1)
        self.assertFalse(gh.issues[0].get("comments"))


class SyncMainTest(unittest.TestCase):
    def sync(self, status, conflict=False, dry=False, issues=()):
        gh = FakeGh(prs=())
        gh.compare, gh.sync_conflict, gh.issues = {"status": status}, conflict, list(issues)
        with redirect_stdout(StringIO()):
            return gh, sync_main.run(gh, cfg(), dry)

    def test_diverged_after_a_squash_is_one_normal_merge_commit(self):
        gh, row = self.sync("diverged")
        self.assertEqual(row["decision"], "merge")
        self.assertEqual(gh.writes(), [("POST", "/repos/o/r/merges",
                                        {"base": "next", "head": "main0", "commit_message": "Merge main into next"}),
                                       ("POST", "/repos/o/r/actions/workflows/checks.yml/dispatches", {"ref": "next"})])
        self.assertFalse([c for c in gh.calls if c[0] == "PATCH" or (c[2] or {}).get("force")])   # never forced

    def test_next_that_contains_main_is_left_alone(self):
        for status in ("identical", "behind"):
            gh, row = self.sync(status)
            self.assertEqual(row["decision"], "none")
            self.assertFalse(gh.writes())

    def test_conflict_changes_nothing_and_opens_an_issue(self):
        gh, row = self.sync("diverged", conflict=True)
        self.assertEqual((row["decision"], row["issue"]), ("conflict", 77))
        self.assertEqual(gh.branches["next"], "base0")
        self.assertEqual([c[:2] for c in gh.writes()],
                         [("POST", "/repos/o/r/merges"), ("POST", "/repos/o/r/issues")])
        self.assertEqual(gh.issues[0]["title"], sync_main.ISSUE_TITLE.format(base="next"))

    def test_conflict_comments_on_the_open_issue_instead_of_a_second_one(self):
        old = {"number": 5, "title": sync_main.ISSUE_TITLE.format(base="next")}
        gh, row = self.sync("diverged", conflict=True, issues=[old])
        self.assertEqual(row["issue"], 5)
        self.assertIn(("POST", "/repos/o/r/issues/5/comments"), [c[:2] for c in gh.writes()])
        self.assertNotIn(("POST", "/repos/o/r/issues"), [c[:2] for c in gh.writes()])

    def test_dry_run_sends_no_write(self):
        gh, row = self.sync("ahead", dry=True)
        self.assertEqual(row["decision"], "merge")
        self.assertFalse(gh.writes())

    def test_unknown_status_is_reported(self):
        gh, row = self.sync(None)
        self.assertEqual(row["decision"], "report")
        self.assertFalse(gh.writes())


class SyncTokenTest(unittest.TestCase):
    """The optional sync token (cfg["sync_api"]) is used for the merges call only."""

    def run_sync(self, token, status="diverged", workflows_409=False, conflict=False):
        gh = FakeGh(prs=())
        gh.compare, gh.workflows_409, gh.sync_conflict = {"status": status}, workflows_409, conflict
        c = cfg()
        merger = None
        if token:
            merger = FakeGh(prs=())
            merger.workflows_409, merger.sync_conflict = False, False
            c["sync_api"] = merger
        with redirect_stdout(StringIO()):
            return gh, merger, sync_main.run(gh, c, False)

    def test_the_token_client_makes_only_the_merges_call(self):
        gh, merger, row = self.run_sync(True, workflows_409=True)   # the Actions token would be refused
        self.assertEqual(row["decision"], "merge")
        self.assertEqual([c[:2] for c in merger.calls], [("POST", "/repos/o/r/merges")])
        self.assertEqual(merger.calls[0][2], {"base": "next", "head": "main0", "commit_message": "Merge main into next"})
        self.assertNotIn("/merges", [c[1].replace("/repos/o/r", "") for c in gh.calls])
        self.assertIn(("POST", "/repos/o/r/actions/workflows/checks.yml/dispatches"), [c[:2] for c in gh.writes()])

    def test_without_the_token_nothing_changes(self):
        gh, _, row = self.run_sync(False)
        self.assertEqual(row["decision"], "merge")
        self.assertEqual(gh.writes()[0][:2], ("POST", "/repos/o/r/merges"))

    def test_a_workflows_permission_409_without_a_token_says_the_token_is_missing(self):
        gh, _, row = self.run_sync(False, workflows_409=True)
        self.assertEqual((row["decision"], row["issue"]), ("conflict", 77))
        self.assertIn("sync_token", row["reasons"][0])
        self.assertNotIn("conflicts with", row["reasons"][0])
        self.assertEqual(gh.branches["next"], "base0")
        self.assertEqual(gh.issues[0]["title"], sync_main.TOKEN_ISSUE_TITLE.format(base="next"))
        self.assertIn("sync_token", gh.issues[0]["body"])

    def test_a_real_conflict_is_still_a_conflict_with_or_without_a_token(self):
        gh, _, row = self.run_sync(False, conflict=True)
        self.assertIn("conflicts with", row["reasons"][0])
        self.assertEqual(gh.issues[0]["title"], sync_main.ISSUE_TITLE.format(base="next"))
        gh = FakeGh(prs=())
        gh.compare = {"status": "diverged"}
        c = cfg()
        refusing = FakeGh(prs=())
        refusing.sync_conflict = True
        c["sync_api"] = refusing
        with redirect_stdout(StringIO()):
            row = sync_main.run(gh, c, False)
        self.assertIn("conflicts with", row["reasons"][0])
        self.assertEqual(gh.branches["next"], "base0")

    def test_a_workflows_409_even_with_a_token_is_not_called_a_missing_token(self):
        gh = FakeGh(prs=())
        gh.compare = {"status": "diverged"}
        c = cfg()
        refusing = FakeGh(prs=())
        refusing.workflows_409 = True   # the token itself lacks the scope
        c["sync_api"] = refusing
        with redirect_stdout(StringIO()):
            row = sync_main.run(gh, c, False)
        self.assertEqual(row["decision"], "conflict")
        self.assertNotIn("set the sync_token", row["reasons"][0])

    def test_other_errors_are_not_swallowed_and_change_nothing(self):
        gh = FakeGh(prs=())
        gh.compare = {"status": "diverged"}
        c = cfg()
        broken = FakeGh(prs=())
        broken.fail = {"/merges": 500}
        c["sync_api"] = broken
        with self.assertRaises(bot.ApiError):
            sync_main.run(gh, c, False)
        self.assertFalse(gh.writes())

    def test_a_frozen_base_waits_and_the_token_is_not_used(self):
        gh = FakeGh(prs=())
        gh.compare = {"status": "diverged"}
        c = cfg()
        merger = FakeGh(prs=())
        c["sync_api"] = merger
        with mock.patch.object(sync_main, "freeze", return_value={"reason": "next is red"}):
            row = sync_main.run(gh, c, False)
        self.assertEqual(row["decision"], "wait")
        self.assertFalse(merger.calls)
        self.assertFalse(gh.writes())

    def test_main_wires_the_token_only_into_cfg(self):
        from botvaerk_next import __main__ as entry
        seen = {}
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "gh", "GITHUB_REPOSITORY": "o/r", "SYNC_TOKEN": "pat", "INPUT_BASE": "next"}), \
                mock.patch.dict(entry.ACTIONS, {"sync": lambda api, c, dry: seen.update(api=api, cfg=c) or 0}):
            self.assertEqual(entry.main(["sync", "--dry-run"]), 0)
        self.assertEqual((seen["api"].token, seen["cfg"]["sync_api"].token), ("gh", "pat"))
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "gh", "GITHUB_REPOSITORY": "o/r", "INPUT_BASE": "next"}), \
                mock.patch.dict(entry.ACTIONS, {"sync": lambda api, c, dry: seen.update(cfg=c) or 0}):
            os.environ.pop("SYNC_TOKEN", None)
            entry.main(["sync"])
        self.assertNotIn("sync_api", seen["cfg"])


def sync_msg(parents):
    return {"commit": {"message": "Merge main into next"}, "parents": [{"sha": p} for p in parents]}


class SyncOnTopTest(unittest.TestCase):
    """The red head is one or more `Merge main into next` commits on top of the PR merge(s): revert through them."""

    def red_next(self, syncs=1, head_files=None, group=False):
        gh = WatchTest().red_next(attempt=2)
        names = ["s%d" % i for i in range(syncs, 0, -1)]   # s2 is the head of two, s1 sits on the PR merge
        gh.branches["next"] = names[0]
        for i, n in enumerate(names):
            gh.add_run(n, "next", False, 2) if i == 0 else None
            gh.commits[n] = sync_msg([(names + ["m1"])[i + 1], "mainc"])
            gh.commits[n]["commit"]["tree"] = {"sha": "tree-h"}
        gh.runs["m1"] = []
        trailer = "\n\nNext-group: 41,42" if group else ""
        gh.commits["m1"] = {"commit": {"message": "Merge pull request #%d from o/b" % (42 if group else 41) + trailer,
                                       "tree": {"sha": "tree-m"}}, "parents": [{"sha": "m0" if group else "p1"}, {"sha": "x"}]}
        if group:
            gh.commits["m0"] = {"commit": {"message": "Merge pull request #41 from o/b" + trailer, "tree": {"sha": "tree-m0"}},
                                "parents": [{"sha": "p1"}, {"sha": "x"}]}
        gh.commits["p1"]["commit"]["tree"] = {"sha": "tree-p"}
        merged = {"a": "A1", "c": "C1", "z": "Z"}   # the PR(s) changed a, added c; z comes along unchanged
        gh.trees = {"tree-p": {"a": "A0", "z": "Z"}, "tree-m": merged, "tree-m0": {"a": "A1", "z": "Z"},
                    "tree-h": head_files or {**merged, "d": "D"}}   # main added d
        return gh

    def revert(self, gh):
        with redirect_stdout(StringIO()):
            return watch.run(gh, cfg(), False)

    def check_reverted(self, gh, row, prs, head):
        self.assertEqual((row["decision"], row["prs"]), ("revert", prs))
        tree = next(c[2] for c in gh.calls if c[0] == "POST" and c[1].endswith("/git/trees"))
        self.assertEqual(tree["base_tree"], "tree-h")
        self.assertEqual(sorted(tree["tree"], key=lambda e: e["path"]), [
            {"path": "a", "mode": "100644", "type": "blob", "sha": "A0"},
            {"path": "c", "mode": "100644", "type": "blob", "sha": None}])
        commit = next(c[2] for c in gh.calls if c[0] == "POST" and c[1].endswith("/git/commits"))
        self.assertEqual((commit["tree"], commit["parents"]), ("newtree", [head]))
        self.assertIn("Revert " + ", ".join("#%d" % n for n in prs), commit["message"])
        merges = ", ".join("%s (#%d)" % (sha, n) for sha, n in zip(["m0", "m1"][-len(prs):], prs))
        self.assertIn("This reverts the merge of pull request " + merges, commit["message"])   # not the sync sha
        self.assertNotIn("reverts " + head, commit["message"])
        self.assertEqual(next(c[2] for c in gh.calls if c[0] == "PATCH"), {"sha": "revert1", "force": False})
        self.assertEqual(len([c for c in gh.writes("POST") if c[1].endswith("/comments")]), len(prs))
        self.assertEqual(len([c for c in gh.writes("POST") if c[1].endswith("/labels")]), len(prs))
        self.assertIn("/actions/workflows/checks.yml/dispatches", [c[1].removeprefix("/repos/o/r") for c in gh.writes("POST")])

    def test_a_sync_merge_on_top_of_the_pr_merge_is_looked_through(self):
        gh = self.red_next()
        self.check_reverted(gh, self.revert(gh), [41], "s1")

    def test_two_sync_merges_on_top(self):
        gh = self.red_next(syncs=2)
        self.check_reverted(gh, self.revert(gh), [41], "s2")

    def test_a_group_with_a_sync_on_top_is_reverted_as_a_whole(self):
        gh = self.red_next(group=True)
        self.check_reverted(gh, self.revert(gh), [41, 42], "s1")

    def test_a_file_the_sync_touched_is_reported_never_guessed(self):
        gh = self.red_next(head_files={"a": "A2", "c": "C1", "z": "Z"})
        row = self.revert(gh)
        self.assertEqual(row["decision"], "report")
        self.assertIn("a", row["reasons"][0])
        only_issue(self, gh)

    def test_a_deleted_file_counts_as_touched(self):
        gh = self.red_next(head_files={"a": "A1", "z": "Z"})
        self.assertEqual(self.revert(gh)["decision"], "report")
        only_issue(self, gh)

    def test_a_merge_that_is_not_main_is_no_sync(self):
        gh = self.red_next()
        gh.compare = {"status": "diverged"}
        self.assertEqual(self.revert(gh)["decision"], "report")
        only_issue(self, gh)

    def test_a_sync_on_top_of_something_that_is_no_pr_merge_is_reported(self):
        gh = self.red_next()
        gh.commits["m1"]["commit"]["message"] = "Fix by hand"
        self.assertEqual(self.revert(gh)["decision"], "report")
        only_issue(self, gh)


    def test_a_submodule_entry_of_the_merge_is_reported_never_written(self):
        gh = self.red_next()
        gh.trees["tree-m"]["a"] = gh.trees["tree-h"]["a"] = ("160000", "S1")
        row = self.revert(gh)
        self.assertEqual(row["decision"], "report")
        self.assertIn("submodule", row["reasons"][0])
        only_issue(self, gh)

    def test_a_file_that_became_a_directory_is_reported_never_written(self):
        gh = self.red_next(head_files={"a": "A1", "c": "C1", "c/x": "X", "z": "Z"})
        gh.trees["tree-m"]["c/x"] = "X"
        row = self.revert(gh)
        self.assertEqual(row["decision"], "report")
        self.assertIn("directory", row["reasons"][0])
        only_issue(self, gh)


class RevertWriteFailureTest(unittest.TestCase):
    """A plannable revert whose write fails every time must not freeze next forever."""

    def failing(self, prs=(3, 5), path="/git/commits"):
        gh = WatchTest().red_next(attempt=2)
        gh.prs = FakeGh(prs=prs).prs
        gh.fail = {path: 500}
        return gh

    def watch(self, gh):
        out = StringIO()
        with redirect_stdout(out), redirect_stderr(StringIO()):
            row = watch.run(gh, cfg(), False)
            code = watch.main(gh, cfg(), False)
        return row, code

    def test_a_failed_write_is_reported_in_an_issue_without_touching_the_prs(self):
        gh = self.failing()
        row, code = self.watch(gh)
        self.assertEqual((row["decision"], row["issue"], code), ("report", 77, 0))
        self.assertIn("writing the revert of #41 failed", row["reasons"][0])
        self.assertEqual(len(gh.issues), 1)   # the second run (main) found the first issue and wrote nothing new
        self.assertEqual(gh.issues[0]["title"], "next is red: m1")
        self.assertIn("<!-- next-revert-failed: m1 -->", gh.issues[0]["body"])
        self.assertFalse([c for c in gh.writes() if "/issues/41/" in c[1] or c[0] == "PATCH"])

    def test_the_next_runs_let_only_the_unblock_pr_land(self):
        gh = self.failing(prs=(3, 5))
        self.watch(gh)
        text = "next is red and the watch failed to revert it (see the issue next is red: m1); only a PR with the label next:unblock (the repair) lands"
        rows = run_queue(gh)
        self.assertEqual([(r["decision"], r["reasons"]) for r in rows], [("wait", [text])])
        gh.prs[5]["labels"].append({"name": "next:unblock"})
        rows = run_queue(gh)
        self.assertEqual([(r.get("pr"), r["decision"]) for r in rows], [(None, "wait"), (5, "merged"), (3, "merged")])

    def test_a_closed_issue_removes_the_marker_and_the_freeze_returns(self):
        gh = self.failing(prs=(3,))
        self.watch(gh)
        gh.issues.clear()
        self.assertEqual([r["decision"] for r in run_queue(gh)], ["wait"])
        self.assertIn("waiting for the watch", run_queue(gh)[0]["reasons"][0])

    def test_a_ref_update_that_lost_a_race_is_not_a_failure(self):
        gh = self.failing(path="")
        request = gh.request

        def moved(method, path, body=None):
            if method == "PATCH":
                gh.branches["next"] = "other"
                raise bot.ApiError(422, "not a fast forward")
            return request(method, path, body)
        gh.request = moved
        row, code = self.watch(gh)
        self.assertEqual((row["decision"], code, gh.issues), ("wait", 0, []))

    def test_a_report_comments_on_the_open_issue_once(self):
        gh = WatchTest().red_next(attempt=2)
        gh.commits["m1"]["commit"]["message"] = "Fix by hand"
        gh.issues = [{"number": 9, "title": "next is red: m1", "body": "old", "user": BOT_USER, "labels": [{"name": "next-red"}]}]
        for _ in range(2):
            with redirect_stdout(StringIO()):
                self.assertEqual(watch.main(gh, cfg(), False), 0)
        self.assertEqual(len(gh.issues), 1)
        self.assertEqual(len(gh.issues[0]["comments"]), 1)


class StuckTest(unittest.TestCase):
    """A head checked or frozen for too long is reported; lost runs stop freezing after freeze_timeout_minutes."""

    def head(self, minutes, running=True, attempt=2):
        gh = FreezeTest().frozen(attempt=attempt, prs=(3,))
        gh.runs["m1"] = []
        gh.add_run("m1", "next", not running and True, attempt, created="2026-01-01T%02d:%02d:00Z" % divmod(720 - minutes, 60))
        if running:
            run, job = gh.runs["m1"][0]
            run.update(status="in_progress", conclusion=None)
            job.update(status="in_progress", conclusion=None)
        return gh

    def test_fresh_running_checks_freeze_without_a_report(self):
        gh = self.head(10)
        self.assertEqual([r["decision"] for r in run_queue(gh)], ["wait"])
        self.assertEqual(gh.issues, [])

    def test_checks_running_longer_than_the_run_timeout_still_freeze_but_are_reported(self):
        gh = self.head(50)
        self.assertEqual([r["decision"] for r in run_queue(gh)], ["wait"])
        self.assertEqual(len(gh.issues), 1)
        self.assertIn("frozen for more than 45 minutes", gh.issues[0]["body"])

    def test_checks_running_longer_than_the_freeze_limit_no_longer_freeze(self):
        gh = self.head(100)
        self.assertEqual([r.get("pr") for r in run_queue(gh) if r["decision"] == "merged"], [3])
        self.assertIn("for more than 90 minutes: the freeze no longer applies", gh.issues[0]["body"])

    def test_the_limit_is_configurable(self):
        gh = self.head(100)
        rows = run_queue(gh, freeze_timeout_minutes=120)
        self.assertEqual([r["decision"] for r in rows], ["wait"])

    def test_a_red_head_waiting_for_the_watch_too_long_is_reported(self):
        gh = self.head(60, running=False)
        gh.runs["m1"][0][0]["conclusion"], gh.runs["m1"][0][1]["conclusion"] = "failure", "failure"
        self.assertEqual([r["decision"] for r in run_queue(gh)], ["wait"])
        self.assertEqual(len(gh.issues), 1)
        self.assertIn("next is red, waiting for the watch", gh.issues[0]["body"])

    def test_dry_run_reports_nothing(self):
        gh = self.head(100)
        gh.dry_run = True
        tested_merge.run(gh, cfg(), True)
        self.assertEqual(gh.issues, [])
        self.assertFalse(gh.writes())


class FreezeTest(unittest.TestCase):
    """The queue and the sync land nothing while base is red or still being checked."""

    def frozen(self, attempt=2, flakes="", prs=(3,), label=None, revertible=True):
        gh = WatchTest().red_next(attempt=attempt, flakes=flakes)
        gh.prs = FakeGh(prs=prs).prs
        for n in prs:
            gh.prs[n]["labels"] += [{"name": label}] if label else []
        if not revertible:
            gh.commits["m1"]["commit"]["message"] = "Fix by hand"
        return gh

    def rows(self, gh):
        return run_queue(gh)

    def assert_waits(self, gh, text):
        rows = self.rows(gh)
        self.assertEqual([(r["decision"], r["reasons"]) for r in rows], [("wait", [text])])
        self.assertFalse([c for c in gh.writes() if "/merges" in c[1] or "/git/" in c[1] or "/pulls/" in c[1]])
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.assertEqual(tested_merge.main(gh, cfg(), False), 0)

    def test_a_red_head_with_a_pending_revert_lands_nothing(self):
        self.assert_waits(self.frozen(), "next is red, waiting for the watch")

    def test_a_red_head_the_watch_will_rerun_lands_nothing(self):
        self.assert_waits(self.frozen(attempt=1), "next is red, waiting for the watch")

    def test_a_red_head_under_sync_merges_that_can_be_reverted_waits_too(self):
        gh = SyncOnTopTest().red_next()
        gh.prs = FakeGh(prs=(3,)).prs
        self.assert_waits(gh, "next is red, waiting for the watch")

    def test_running_checks_of_the_head_lands_nothing(self):
        gh = self.frozen()
        gh.runs["m1"] = []
        gh.add_run("m1", "next", True)
        run, job = gh.runs["m1"][0]
        run.update(status="in_progress", conclusion=None)
        job.update(status="in_progress", conclusion=None)
        self.assert_waits(gh, "next is still being checked, waiting for the checks")

    def test_a_revert_commit_that_is_being_verified_is_normal(self):
        gh = self.frozen()
        gh.runs["m1"] = []
        gh.add_run("m1", "next", True)
        run, job = gh.runs["m1"][0]
        run.update(status="in_progress", conclusion=None)
        job.update(status="in_progress", conclusion=None)
        gh.commits["m1"] = {"commit": {"message": "Revert #41\n\nThis reverts x"}, "parents": [{"sha": "p1"}]}
        self.assertEqual([r["pr"] for r in self.rows(gh) if r["decision"] == "merged"], [3])

    def test_a_green_head_lands_normally(self):
        gh = self.frozen()
        gh.runs["m1"] = []
        gh.add_run("m1", "next", True)
        self.assertEqual([r["pr"] for r in self.rows(gh) if r["decision"] == "merged"], [3])

    def test_a_head_nothing_was_dispatched_on_is_not_frozen(self):
        gh = FakeGh(prs=(3,))
        self.assertEqual([r["pr"] for r in self.rows(gh) if r["decision"] == "merged"], [3])

    def test_a_known_flake_does_not_freeze(self):
        gh = self.frozen(flakes="checks\n")
        self.assertEqual([r["pr"] for r in self.rows(gh) if r["decision"] == "merged"], [3])

    def test_red_and_not_revertible_lets_only_the_unblock_pr_land(self):
        text = "next is red and the watch cannot revert it; only a PR with the label next:unblock (the repair) lands"
        self.assert_waits(self.frozen(revertible=False), text)
        gh = self.frozen(revertible=False, prs=(3, 5))
        gh.prs[5]["labels"].append({"name": "next:unblock"})
        rows = self.rows(gh)
        self.assertEqual([(r.get("pr"), r["decision"]) for r in rows], [(None, "wait"), (5, "merged"), (3, "merged")])

    def test_the_unblock_label_does_not_help_while_the_watch_can_still_revert(self):
        self.assert_waits(self.frozen(label="next:unblock"), "next is red, waiting for the watch")

    def test_the_queue_stops_after_a_landing_until_its_checks_are_green(self):
        gh = FakeGh(prs=(3, 5))
        add_run = gh.add_run
        gh.add_run = lambda sha, branch, ok, attempt=1: add_run(sha, branch, ok, attempt) if branch != "next" else None
        rows = run_queue(gh)   # the checks on next are dispatched but not visible yet after the landing
        self.assertEqual([(r.get("pr"), r["decision"]) for r in rows], [(3, "merged"), (None, "wait")])

    def test_the_sync_does_not_move_a_red_head(self):
        gh = self.frozen()
        gh.compare = {"status": "diverged"}
        with redirect_stdout(StringIO()):
            row = sync_main.run(gh, cfg(), False)
        self.assertEqual(row["decision"], "wait")
        self.assertFalse(gh.writes())
        with redirect_stdout(StringIO()):
            self.assertEqual(sync_main.main(gh, cfg(), False), 0)

    def test_the_queue_does_not_sync_while_frozen(self):
        gh = self.frozen()
        gh.compare = {"status": "diverged"}
        self.rows(gh)
        self.assertFalse(gh.writes())

    def test_dry_run_reads_only(self):
        gh = self.frozen()
        self.assertEqual([r["decision"] for r in tested_merge.run(gh, cfg(), True)], ["wait"])
        self.assertFalse(gh.writes())


class UnseenHeadTest(unittest.TestCase):
    """A person merged into next and dispatched the check workflows: the bot has other runs on the head (all green), but none
    of the workflows that carry `checks`. That is no verdict, not red; the watch starts the checks once."""

    def person_merged(self, prs=(3,), created="2026-01-01T11:50:00Z"):
        gh = WatchTest().red_next()
        gh.runs["m1"] = []
        gh.add_run("m1", "next", True, created=created)   # a light check the bot dispatched: another workflow, another job
        run, job = gh.runs["m1"][0]
        run.update(workflow_id=2, path=".github/workflows/other.yml")
        job["name"] = "light"
        gh.add_run("m1", "next", False)   # pr-checks the person dispatched: ignored, whatever it concluded
        gh.runs["m1"][1][0].update(actor={"login": "someone"}, triggering_actor={"login": "someone"})
        gh.prs = FakeGh(prs=prs).prs
        return gh

    def watch(self, gh):
        with redirect_stdout(StringIO()):
            return watch.run(gh, cfg(), False)

    def dispatches(self, gh):
        return [c for c in gh.writes("POST") if c[1].endswith("/workflows/checks.yml/dispatches")]

    def test_the_state_is_no_verdict_not_red(self):
        st = common.commit_state(self.person_merged(), "m1", "next", ["checks"], ["checks.yml"])
        self.assertEqual((st["state"], st["unchecked"], st["seen"]), (plan.WAIT, ["checks.yml"], True))
        self.assertIn("watch starts the checks", st["reasons"][0])
        old = common.commit_state(self.person_merged(), "m1", "next", ["checks"])   # without the workflows: unchanged
        self.assertEqual((old["state"], old["unchecked"]), (plan.RED, []))

    def test_the_watch_dispatches_the_checks_on_base_once(self):
        gh = self.person_merged()
        self.assertEqual(self.watch(gh)["decision"], "dispatch")
        self.assertEqual([c[2] for c in self.dispatches(gh)], [{"ref": "next"}])
        self.assertEqual(len(gh.writes()), 1)
        self.assertEqual(self.watch(gh)["decision"], "ok")   # the bot run finished green: verdict
        self.assertEqual(len(self.dispatches(gh)), 1)

    def test_no_second_dispatch_while_the_bot_run_is_queued_or_running(self):
        gh = self.person_merged()
        self.watch(gh)
        run, job = gh.runs["m1"][-1]
        run.update(status="in_progress", conclusion=None)
        job.update(status="in_progress", conclusion=None)
        for _ in range(2):
            self.assertEqual(self.watch(gh)["decision"], "wait")
        self.assertEqual(len(self.dispatches(gh)), 1)

    def test_dry_run_dispatches_nothing(self):
        gh = self.person_merged()
        with redirect_stdout(StringIO()):
            self.assertEqual(watch.run(gh, cfg(), True)["decision"], "dispatch")
        self.assertFalse(gh.writes())

    def test_the_queue_waits_for_the_verdict_then_lands(self):
        gh = self.person_merged()
        rows = run_queue(gh)
        self.assertEqual([(r["decision"], r["reasons"]) for r in rows],
                         [("wait", ["next has no bot verdict yet, waiting for the watch to start the checks"])])
        self.assertFalse([c for c in gh.writes() if "/merges" in c[1] or "/git/" in c[1] or "/pulls/" in c[1]])
        self.watch(gh)
        run, job = gh.runs["m1"][-1]   # the dispatched checks are running
        run.update(status="in_progress", conclusion=None)
        job.update(status="in_progress", conclusion=None)
        self.assertEqual([r["reasons"] for r in run_queue(gh)], [["next is still being checked, waiting for the checks"]])
        run.update(status="completed", conclusion="success")
        job.update(status="completed", conclusion="success")
        self.assertEqual([r["pr"] for r in run_queue(gh) if r["decision"] == "merged"], [3])

    def test_the_freeze_escape_still_applies(self):
        gh = self.person_merged()
        self.watch(gh)   # dispatched, but the check run is queued for 180 minutes (limit 90)
        run, job = gh.runs["m1"][-1]
        run.update(status="queued", conclusion=None, created_at="2026-01-01T09:00:00Z")
        job.update(status="queued", conclusion=None)
        rows = run_queue(gh)
        self.assertEqual([r["pr"] for r in rows if r["decision"] == "merged"], [3])
        self.assertIn("freeze no longer applies", gh.issues[0]["body"])

    def typo_head(self):
        gh = self.person_merged()
        self.watch(gh)   # dispatched; now the bot's run finished, but without a job called `checks`
        gh.runs["m1"][-1][1]["name"] = "typo"
        return gh

    def test_a_completed_bot_run_without_the_job_is_reported_never_reverted_or_rerun(self):
        gh = self.typo_head()
        for _ in range(2):
            row = self.watch(gh)
            self.assertEqual(row["decision"], "report")
            self.assertIn("required job(s) `checks` missing from finished bot runs: check tested_checks/job names", row["reasons"][0])
        self.assertEqual(len(self.dispatches(gh)), 1)   # no second dispatch
        self.assertFalse([c for c in gh.writes() if "/git/" in c[1] or "rerun" in c[1]])   # no revert, no re-run
        self.assertEqual(len(gh.issues), 1)
        self.assertIn("missing from finished bot runs", gh.issues[0]["body"])

    def test_a_missing_job_freezes_like_not_revertible_so_the_unblock_pr_lands(self):
        gh = self.typo_head()
        gh.prs = FakeGh(prs=(3, 5)).prs
        gh.prs[5]["labels"].append({"name": "next:unblock"})
        rows = run_queue(gh)
        self.assertEqual([(r.get("pr"), r["decision"]) for r in rows], [(None, "wait"), (5, "merged"), (3, "merged")])
        self.assertIn("a required job is missing", rows[0]["reasons"][0])

    def test_a_red_without_a_failed_run_is_never_a_rerun_or_a_revert(self):
        gh = WatchTest().red_next()
        gh.runs["m1"][0][1]["name"] = "typo"   # the bot's run succeeded but has no `checks` job
        gh.runs["m1"][0][0]["conclusion"] = "success"
        st = common.commit_state(gh, "m1", "next", ["checks"], ["checks.yml"])
        self.assertEqual((st["state"], st["failed_runs"], st["missing"]), (plan.RED, [], True))
        row = self.watch(gh)
        self.assertEqual(row["decision"], "report")
        self.assertFalse([c for c in gh.writes() if "/git/" in c[1] or "rerun" in c[1]])
        self.assertEqual(len(gh.issues), 1)

    def test_a_dry_run_reports_nothing_for_a_missing_job(self):
        gh = self.typo_head()
        n = len(gh.writes())
        with redirect_stdout(StringIO()):
            self.assertEqual(watch.run(gh, cfg(), True)["decision"], "report")
        self.assertEqual((len(gh.writes()), gh.issues), (n, []))

    def test_the_timer_starts_at_the_check_workflow_run_not_at_unrelated_runs(self):
        gh = self.person_merged(created="2026-01-01T09:00:00Z")   # an old light check, 180 minutes, limit 90
        rows = run_queue(gh)   # no check run yet: the freeze holds, the watch has not started the checks
        self.assertEqual([r["decision"] for r in rows], ["wait"])
        self.assertEqual(rows[0]["reasons"], ["next has no bot verdict yet, waiting for the watch to start the checks"])
        self.assertFalse([c for c in gh.writes() if "/merges" in c[1]])
        self.assertNotIn("queued or running", "".join(i["body"] for i in gh.issues))   # accurate text: not started yet
        self.assertIn("waiting for the watch to start the checks", gh.issues[0]["body"])
        gh.issues.clear()
        self.watch(gh)   # the checks are dispatched and queued just now
        run, job = gh.runs["m1"][-1]
        run.update(status="queued", conclusion=None, created_at="2026-01-01T11:55:00Z")
        job.update(status="queued", conclusion=None)
        rows = run_queue(gh)
        self.assertEqual([r["decision"] for r in rows], ["wait"])
        self.assertEqual(rows[0]["reasons"], ["next is still being checked, waiting for the checks"])
        self.assertEqual(gh.issues, [])
        run.update(created_at="2026-01-01T09:00:00Z")   # queued for 180 minutes: now it times out, with the real reason
        rows = run_queue(gh)
        self.assertEqual([r.get("pr") for r in rows if r["decision"] == "merged"], [3])
        self.assertIn("queued or running for more than 90 minutes", gh.issues[0]["body"])


class StateTest(unittest.TestCase):
    def test_running_checks_wait_and_a_failure_counts_only_when_nothing_runs(self):
        gh = FakeGh(prs=())
        gh.add_run("s", "next", False)
        gh.add_run("s", "next", True)
        gh.runs["s"][1][0]["workflow_id"], gh.runs["s"][1][0]["status"] = 2, "in_progress"
        gh.runs["s"][1][1].update(status="in_progress", conclusion=None)
        self.assertEqual(common.commit_state(gh, "s", "next", ["checks"])["state"], plan.WAIT)

    def test_only_workflow_dispatch_runs_count_not_pull_request_runs_of_the_same_branch(self):
        gh = FakeGh(prs=())
        gh.add_run("s", "next", True)
        gh.add_run("s", "next", False)
        gh.runs["s"][1][0].update(event="pull_request", workflow_id=2, run_number=99, pull_requests=[{"number": 7}])
        st = common.commit_state(gh, "s", "next", ["checks"])
        self.assertEqual((st["state"], st["failed"], st["failed_runs"]), (plan.GREEN, [], []))
        gh.runs["s"] = [gh.runs["s"][1]]   # a next -> main PR run alone is no evidence
        self.assertEqual(common.commit_state(gh, "s", "next", ["checks"])["state"], plan.WAIT)


class ReleaseFreezeTest(unittest.TestCase):
    """While the release PR (next -> main) is ready for review the queue lands nothing; revert and sync still work."""

    def gh(self, draft=None, prs=(3, 5)):
        gh = FakeGh(prs=prs)
        if draft is not None:   # the release PR: head next, base main (the default branch), no merge:ready label
            gh.prs[50] = {"number": 50, "state": "open", "draft": draft, "mergeable": True, "created_at": "2026-01-01",
                          "labels": [], "base": {"ref": "main", "repo": {"full_name": REPO, "default_branch": "main"}},
                          "head": {"sha": "n0", "ref": "next", "repo": {"full_name": REPO}}}
        return gh

    def test_a_ready_release_pr_freezes_the_queue_without_any_write(self):
        gh = self.gh(draft=False)
        rows = run_queue(gh)
        self.assertEqual([(r["decision"], r["pr"]) for r in rows], [("frozen", 50)])
        self.assertEqual(rows[0]["reasons"], ["release PR #50 is ready for review: nothing lands on next until it is "
                                              "merged or back to draft"])
        self.assertFalse(gh.writes())
        self.assertEqual(gh.branches["next"], "base0")
        self.assertEqual(sum(1 for c in gh.calls if c[1].startswith("/repos/o/r/pulls?state=open&head=o:next")), 1)

    def test_a_release_pr_that_becomes_ready_during_the_run_stops_the_landing(self):
        gh = self.gh(draft=True)
        looks = []
        request = gh.request

        def flipping(method, path, body=None):
            if method == "GET" and "head=o:next" in path:   # first lookup: draft, second: ready
                looks.append(path)
                gh.prs[50]["draft"] = len(looks) < 2
            return request(method, path, body)
        gh.request = flipping
        rows = run_queue(gh)
        self.assertEqual([(r["decision"], r["pr"]) for r in rows], [("frozen", 50)])
        self.assertEqual(len(looks), 2)
        self.assertFalse(gh.writes("PATCH"))
        self.assertEqual(gh.branches["next"], "base0")
        self.assertFalse([b for b in gh.branches if b.startswith("next-test/")])   # the temp branch is deleted
        self.assertTrue(all({"name": "merge:ready"} in gh.prs[n]["labels"] for n in (3, 5)))

    def test_a_frozen_run_exits_zero(self):
        gh = self.gh(draft=False)
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()):
            code = tested_merge.main(gh, cfg(), False)
        self.assertEqual(code, 0)
        self.assertIn('"decision": "frozen"', out.getvalue())

    def test_a_draft_release_pr_does_not_freeze(self):
        rows = run_queue(self.gh(draft=True))
        self.assertEqual([r["pr"] for r in rows if r["decision"] == "merged"], [3, 5])

    def test_no_release_pr_does_not_freeze(self):
        rows = run_queue(self.gh())
        self.assertEqual([r["pr"] for r in rows if r["decision"] == "merged"], [3, 5])

    def test_the_param_off_does_not_freeze_and_does_not_look(self):
        gh = self.gh(draft=False)
        rows = run_queue(gh, freeze_while_release_pr_ready="false")
        self.assertEqual([r["pr"] for r in rows if r["decision"] == "merged"], [3, 5])
        self.assertFalse([c for c in gh.calls if "head=o:next" in c[1]])

    def test_the_param_is_validated_and_defaults_on(self):
        self.assertTrue(common.load_cfg(ENV)["freeze_while_release_pr_ready"])
        self.assertFalse(common.load_cfg({**ENV, "INPUT_FREEZE_WHILE_RELEASE_PR_READY": "false"})["freeze_while_release_pr_ready"])
        with self.assertRaises(ValueError):
            common.load_cfg({**ENV, "INPUT_FREEZE_WHILE_RELEASE_PR_READY": "maybe"})

    def test_a_pr_from_another_head_or_base_is_not_the_release_pr(self):
        gh = self.gh(draft=False)
        gh.prs[50]["head"]["ref"] = "claude/feat-1-x"
        self.assertEqual([r["decision"] for r in run_queue(gh) if r["decision"] == "frozen"], [])

    def test_the_sync_still_runs_in_a_frozen_queue_run(self):
        gh = self.gh(draft=False)
        gh.compare = {"status": "diverged"}
        rows = run_queue(gh)
        self.assertEqual([r["decision"] for r in rows], ["frozen"])
        self.assertEqual(gh.branches["next"], "sync1")   # main reached next, no PR landed
        self.assertIn(("POST", "/repos/o/r/merges"), [c[:2] for c in gh.writes()])
        self.assertFalse(gh.writes("PATCH"))

    def test_the_sync_action_and_the_watch_revert_ignore_the_freeze(self):
        gh = self.gh(draft=False, prs=())
        gh.compare = {"status": "diverged"}
        with redirect_stdout(StringIO()):
            row = sync_main.run(gh, cfg(), False)
        self.assertEqual(row["decision"], "merge")
        gh = self.gh(draft=False, prs=())
        gh.branches["next"] = "m1"
        gh.add_run("m1", "next", False, 2)
        gh.commits = {"m1": {"commit": {"message": "Merge pull request #41 from o/claude/feat-41-x"},
                             "parents": [{"sha": "p1"}, {"sha": "p2"}]},
                      "p1": {"commit": {"message": "x", "tree": {"sha": "tree-before"}}, "parents": []}}
        with redirect_stdout(StringIO()):
            row = watch.run(gh, cfg(), False)
        self.assertEqual((row["decision"], row["pr"]), ("revert", 41))
        self.assertFalse([c for c in gh.calls if "head=o:next" in c[1]])   # the watch never looks for the release PR


if __name__ == "__main__":
    unittest.main()


class IssueTrustTest(unittest.TestCase):
    """The human signal is only trusted when the bot wrote it: label next-red AND author github-actions[bot]."""

    def api(self, issue):
        gh = WatchTest().red_next(attempt=2)
        gh.issues = [issue]
        return gh

    def issue(self, **kw):
        base = {"number": 9, "title": "next is red: m1", "body": "old", "user": BOT_USER, "labels": [{"name": "next-red"}]}
        base.update(kw)
        return base

    def test_find_needs_label_and_bot_author_not_the_title_alone(self):
        from botvaerk_next import report
        self.assertEqual(report.find(self.api(self.issue()), "m1")["number"], 9)
        for bad in (self.issue(labels=[]), self.issue(user={"login": "mallory", "type": "User"}), self.issue(user=None),
                    self.issue(pull_request={})):
            self.assertIsNone(report.find(self.api(bad), "m1"))

    def test_the_failed_marker_is_only_trusted_in_bot_comments(self):
        from botvaerk_next import report
        marker = report.failed_marker("m1")
        forged = {"body": marker, "user": {"login": "mallory", "type": "User"}}
        self.assertFalse(report.revert_failed(self.api(self.issue(comments=[forged])), "m1"))
        self.assertTrue(report.revert_failed(self.api(self.issue(comments=[forged, marker])), "m1"))
        self.assertTrue(report.revert_failed(self.api(self.issue(body=marker)), "m1"))

    def test_a_human_made_look_alike_issue_is_not_the_signal_a_new_one_is_opened(self):
        gh = self.api(self.issue(user={"login": "mallory", "type": "User"}))
        gh.commits["m1"]["commit"]["message"] = "Fix by hand"
        with redirect_stdout(StringIO()):
            watch.main(gh, cfg(), False)
        self.assertEqual(len(gh.issues), 2)

    def test_the_same_error_text_is_not_commented_twice_but_a_new_one_is(self):
        from botvaerk_next import report
        gh = self.api(self.issue())
        for lines in (["writing failed: 500"], ["writing failed: 500"], ["writing failed: 502"], ["writing failed: 502"]):
            report.report(gh, cfg(), "m1", lines, write_failed=True)
        self.assertEqual(len(gh.issues[0]["comments"]), 2)
        report.report(gh, cfg(), "m1", ["writing failed: 500"], write_failed=True)
        self.assertEqual(len(gh.issues[0]["comments"]), 3)
