"""Offline flow tests of the `next` bot (queue, watch, sync from main) against a small stateful fake of the GitHub REST API."""
import base64
import re
import unittest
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
    return c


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
        self.sync_conflict, self.issues = False, []
        self.origin, self.tipbase, self.messages, self.auto_merged = {}, {}, [], True
        self.pending, self.always_422 = {}, False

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

    def add_run(self, sha, branch, checks_ok, attempt=1):
        rid = self.sha("run")
        self.runs.setdefault(sha, []).append(({"id": rid, "workflow_id": 1, "run_number": self.n, "status": "completed",
            "conclusion": "success" if checks_ok else "failure", "event": "workflow_dispatch", "head_branch": branch,
            "pull_requests": [], "head_repository": {"full_name": REPO}, "run_attempt": attempt,
            "actor": {"login": bot.BOT_LOGIN}, "triggering_actor": {"login": bot.BOT_LOGIN}, "created_at": f"t{self.n}"},
            {"name": "checks", "status": "completed", "conclusion": "success" if checks_ok else "failure"}))

    def request(self, method, path, body=None):
        self.calls.append((method, path, body))
        p = path.split("?")[0].replace(f"/repos/{REPO}", "")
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
        if method == "GET" and re.fullmatch(r"/pulls/\d+/files", p):
            return [{"filename": "src/a.py"}]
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
            if self.sync_conflict:
                raise bot.ApiError(409, "Merge conflict")
            self.branches[body["base"]] = "sync1"
            return {"sha": "sync1"}
        if (method, p) == ("GET", "/issues"):
            return list(self.issues)
        if (method, p) == ("POST", "/issues"):
            self.issues.append({"number": 77, "title": body["title"]})
            return {"number": 77}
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
            return [{"ref": f"refs/heads/{b}"} for b in self.branches if b.startswith("next-test/")]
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
            return self.commits[m[1]]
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
        self.assertFalse(gh.writes())

    def test_known_flakes_are_never_reverted(self):
        gh = self.red_next(attempt=2, flakes="checks  # slow\n")
        self.assertEqual(self.watch(gh)["decision"], "flake")
        self.assertFalse(gh.writes())

    def test_a_head_that_is_not_a_pr_merge_is_reported_not_reverted(self):
        gh = self.red_next(attempt=2)
        gh.commits["m1"]["commit"]["message"] = "Fix by hand"
        row = self.watch(gh)
        self.assertEqual(row["decision"], "report")
        self.assertFalse(gh.writes())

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


if __name__ == "__main__":
    unittest.main()
