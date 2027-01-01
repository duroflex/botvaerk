"""Offline flow tests of the merge bot (queue, watch) on the trunk against a small stateful fake forge."""
import json
import os
import unittest
from unittest import mock
from datetime import datetime, timezone
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO

from botvaerk_merge import pr_rules as bot
from botvaerk_forge import ForgeError
from botvaerk_forge.fake import FakeForge
from botvaerk_merge import common, plan, tested_merge, watch

REPO = "o/r"
ENV = {"INPUT_BASE": "main", "INPUT_TRUNK": "true", "INPUT_PR_CHECKS": "gate", "INPUT_TESTED_CHECKS": "checks",
       "INPUT_CHECK_WORKFLOWS": "checks.yml", "INPUT_FLAKE_FILE": ".botvaerk/flakes.txt"}


def cfg(**env):
    c = common.load_cfg({**ENV, **{"INPUT_" + k.upper(): str(v) for k, v in env.items()}})
    now = [0]
    c["clock"], c["sleep"] = (lambda: now[0]), (lambda s: now.__setitem__(0, now[0] + s))
    c["now"] = lambda: datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)   # run timestamps below are relative to it
    return c


BOT_USER = {"login": "github-actions[bot]", "type": "Bot"}
BRANCH_WRITES = ("create_branch", "delete_branch", "move_branch", "create_tree", "create_commit")
LANDING_WRITES = ("merge_branch", "close_pr") + BRANCH_WRITES   # anything that moves or lands code


def made(gh, *kinds):
    """The writes of these kinds, in call order."""
    return [w for w in gh.writes if w[0] in kinds]


class FakeGh(FakeForge):
    """main + open PRs, as a stateful forge. A PR in `bad` makes the `checks` job red on any commit that contains it.
    `fail` maps a write method name to the HTTP status it answers with."""

    def __init__(self, prs=(3, 5, 8), bad=(), conflict=()):
        super().__init__(repo=REPO, branches={"main": "base0"}, prs={
            n: {"number": n, "title": f"PR {n}", "state": "open", "draft": False, "mergeable": True, "created_at": f"2026-01-0{n}",
                "labels": [{"name": "merge:ready"}], "base": {"ref": "main", "repo": {"full_name": REPO}},
                "head": {"sha": f"h{n}", "ref": f"claude/feat-{n}-x", "repo": {"full_name": REPO}}} for n in prs})
        self.contains = {"base0": set()}
        self.bad, self.conflict, self.runs, self.n = set(bad), set(conflict), {}, 0
        self.flakes, self.attempt, self.commits, self.compare_result = "", 1, {}, {"status": "identical"}
        self.issues = []
        self.origin, self.tipbase, self.messages, self.auto_merged = {}, {}, [], True
        self.pending, self.always_422, self.trees, self.fail = {}, False, {}, {}
        self.dispatch_inputs = []   # (workflow, inputs) of every dispatch
        self.markers = []   # writes of the queue-waiting marker (#418), kept apart from `writes` (which moves or changes code)
        self.changed = "src/a.py"   # the file every PR changes unless `files` names others
        self.files = {}   # PR number -> changed file names (default: [changed])

    def sha(self, label):
        self.n += 1
        return f"{label}{self.n}"

    def add_run(self, sha, branch, checks_ok, attempt=1, created=None):
        rid = self.sha("run")
        self.runs.setdefault(sha, []).append(({"id": rid, "workflow_id": 1, "run_number": self.n, "status": "completed",
            "conclusion": "success" if checks_ok else "failure", "event": "workflow_dispatch", "head_branch": branch, "head_sha": sha,
            "pull_requests": [], "head_repository": {"full_name": REPO}, "run_attempt": attempt, "path": ".github/workflows/checks.yml",
            "actor": {"login": bot.BOT_LOGIN}, "triggering_actor": {"login": bot.BOT_LOGIN}, "created_at": created or f"t{self.n}"},
            {"name": "checks", "status": "completed", "conclusion": "success" if checks_ok else "failure"}))

    def _write(self, *record):
        if record[0].endswith("_branch") and record[1].startswith("merge-bot/"):
            self.markers.append(record)
        else:
            self.writes.append(record)
        if record[0] in self.fail:
            raise ForgeError(self.fail[record[0]], "refused")

    def get_pr(self, number):
        if number in self.pending:   # GitHub marks the PR merged a few reads after the ref update
            self.pending[number] -= 1
            if self.pending[number] <= 0:
                self.prs[number].update(state="closed", merged=True)
                del self.pending[number]
        return dict(self.prs[number])

    def pr_files(self, number):
        return [{"filename": f} for f in self.files.get(number, [self.changed])]

    def check_runs(self, sha):
        if sha.startswith("h"):   # PR heads: the gate passed
            n = int(sha[1:])
            return [{"id": f"g{n}", "workflow_id": 9, "run_number": 1, "status": "completed", "event": "pull_request",
                     "pull_requests": [{"number": n}], "head_branch": f"claude/feat-{n}-x", "head_sha": sha,
                     "head_repository": {"full_name": REPO}}]
        return [r for r, _ in self.runs.get(sha, [])]

    def run_jobs(self, run_id):
        if run_id.startswith("g"):
            return [{"name": "gate", "status": "completed", "conclusion": "success"}]
        return [j for rs in self.runs.values() for r, j in rs if r["id"] == run_id]

    def branch_sha(self, branch):
        return self.branches[branch]

    def compare(self, base, head):
        return self.compare_result

    def get_commit(self, sha):
        if sha in self.commits:
            return dict(self.commits[sha], sha=sha)
        return {"commit": {"message": "x", "tree": {"sha": "t-" + sha}}, "parents": []}

    def file_text(self, path, ref):
        self.reads.append(("file_text", path, ref))
        if path == ".botvaerk/config.json":
            return None
        return self.flakes or None

    def get_tree(self, sha):
        ents = {f: (v if isinstance(v, tuple) else ("100644", v)) for f, v in self.trees[sha].items()}
        return {"tree": [{"path": f, "mode": md, "type": "commit" if md == "160000" else "blob", "sha": v}
                         for f, (md, v) in ents.items()]}

    def list_issues(self, state="open", label=None):
        return list(self.issues)

    def list_comments(self, number):
        issue = next((i for i in self.issues if i["number"] == number), None)
        return [b if isinstance(b, dict) else {"body": b, "user": BOT_USER} for b in (issue or {}).get("comments", [])]

    def add_comment(self, number, body):
        self._write("add_comment", number, body)
        issue = next((i for i in self.issues if i["number"] == number), None)
        if issue is not None:
            issue.setdefault("comments", []).append(body)
        return {}

    def create_issue(self, title, body, labels=None):
        self._write("create_issue", title, body, labels)
        self.issues.append({"number": 77, "title": title, "body": body, "user": BOT_USER, "labels": labels})
        return {"number": 77}

    def add_labels(self, number, labels):
        self._write("add_labels", number, list(labels))
        return {}

    def remove_label(self, number, label):
        self._write("remove_label", number, label)
        if label == "merge:ready":
            self.prs[number]["labels"] = []

    def close_pr(self, number):
        self._write("close_pr", number)
        self.prs[number]["state"] = "closed"

    def rerun_failed_jobs(self, run_id):
        self._write("rerun_failed_jobs", run_id)

    def create_branch(self, name, sha):
        self._write("create_branch", name, sha)
        self.branches[name], self.contains[name] = sha, set(self.contains.get(sha, set()))
        self.origin[name] = sha

    def delete_branch(self, name):
        self._write("delete_branch", name)
        self.branches.pop(name, None)

    def merge_branch(self, base, head, message):
        self._write("merge_branch", base, head, message)
        n = int(head[1:])
        if n in self.conflict:
            raise ForgeError(409, "conflict")
        tip = self.sha("t")
        self.branches[base] = tip
        self.contains[base].add(n)
        self.contains[tip] = set(self.contains[base])
        self.tipbase[tip] = self.origin[base]
        self.messages.append(message)
        return {"sha": tip}

    def dispatch_workflow(self, workflow, ref, inputs=None):
        self.dispatch_inputs.append((workflow, inputs))
        self._write("dispatch_workflow", workflow, ref)
        if workflow == "merge-bot.yml":   # the watch waking the caller: starts no check run
            return
        assert workflow in ("checks.yml", "security.yml"), workflow
        sha = self.branches[ref]
        self.add_run(sha, ref, not (self.contains.get(sha, set()) & self.bad))

    def move_branch(self, branch, sha, force=False):
        self._write("move_branch", branch, sha, force)
        if self.always_422 or force or (sha in self.tipbase and self.tipbase[sha] != self.branches[branch]):
            raise ForgeError(422, "Update is not a fast forward")
        self.branches[branch] = sha
        if sha in self.contains:
            self.contains[branch] = set(self.contains[sha])
            for n in self.contains[sha] if self.auto_merged else ():
                if self.auto_merged is True:
                    self.prs[n].update(state="closed", merged=True)
                else:   # an int: merged only after that many reads of the PR
                    self.pending[n] = self.auto_merged

    def create_tree(self, base_tree, entries):
        self._write("create_tree", base_tree, list(entries))
        return {"sha": "newtree"}

    def create_commit(self, message, tree, parents):
        self._write("create_commit", message, tree, list(parents))
        return {"sha": "revert1"}


def only_issue(test, gh):
    """A report changes nothing but opens the one issue `base is red: <sha>` (and exit 0 is the signal)."""
    test.assertEqual([w[0] for w in gh.writes], ["create_issue"])
    test.assertTrue(gh.issues[0]["title"].startswith("base is red: "))
    test.assertEqual(gh.issues[0]["labels"], ["merge-red"])


def run_queue(gh, **env):
    out = StringIO()
    with redirect_stdout(out), redirect_stderr(StringIO()):
        return tested_merge.run(gh, cfg(**env), False)


class QueueWakeTest(unittest.TestCase):
    """#418: a queue that waited for base is started again by the watch that finds base settled, once."""

    MARKER = "merge-bot/queue-waiting/main"
    WAKE = ("dispatch_workflow", "merge-bot.yml", "main")

    def setUp(self):
        self.gh = FakeGh(prs=(3,))
        self.cfg = cfg()
        self.cfg["workflow_ref"] = "o/r/.github/workflows/merge-bot.yml@refs/heads/main"
        self.gh.compare_result = {"status": "identical"}
        self.check("in_progress", None)

    def check(self, status, conclusion):
        """One bot run of the check workflow on the head of main in this state."""
        self.gh.runs["base0"] = []
        self.gh.add_run("base0", "main", conclusion != "failure", attempt=2)
        run, job = self.gh.runs["base0"][0]
        run.update(status=status, conclusion=conclusion)
        job.update(status=status, conclusion=conclusion)

    def queue(self, dry_run=False):
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            return tested_merge.run(self.gh, self.cfg, dry_run)

    def watch(self, dry_run=False):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = watch.main(self.gh, self.cfg, dry_run)
        return code, err.getvalue()

    def wakes(self):
        return [w for w in self.gh.writes if w == self.WAKE]

    def wake_inputs(self):
        return [inputs or {} for workflow, inputs in self.gh.dispatch_inputs if workflow == "merge-bot.yml"]

    def running_for(self, minutes):
        """The check run on the head of main has been running for this long."""
        self.check("in_progress", None)
        self.gh.runs["base0"][0][0]["created_at"] = "2026-01-01T%02d:%02d:00Z" % divmod(720 - minutes, 60)

    def test_ac1_a_queue_wait_on_a_checked_head_is_woken_when_the_checks_are_green(self):
        self.assertEqual([r["decision"] for r in self.queue()], ["wait"])
        self.assertIn(self.MARKER, self.gh.branches)
        self.watch()   # still running
        self.assertEqual(self.wakes(), [])
        self.check("completed", "success")
        self.assertEqual(self.watch()[0], 0)
        self.assertEqual(self.wakes(), [self.WAKE])
        self.assertEqual(self.wake_inputs(), [{}])   # no inputs: the caller runs queue and watch (#420)

    def test_the_whole_wake_path_in_trunk_mode(self):
        """#420 AC4: queue waits, marks; watch sees green, dispatches, clears the marker; the woken run lands the PR."""
        self.assertEqual((self.cfg["base"], self.cfg["test_prefix"]), ("main", "main-test/"))
        self.assertEqual([r["decision"] for r in self.queue()], ["wait"])
        self.assertEqual(self.gh.markers, [("create_branch", self.MARKER, "base0")])
        self.check("completed", "success")
        self.assertEqual(self.watch()[0], 0)
        self.assertEqual((self.wakes(), self.wake_inputs()), ([self.WAKE], [{}]))
        self.assertEqual(self.gh.markers[1:], [("delete_branch", self.MARKER)])
        self.assertEqual([(r.get("pr"), r["decision"]) for r in self.queue()], [(3, "merged")])

    def test_a_marker_of_a_longer_base_name_does_not_count(self):
        other = self.MARKER + "-2"   # the marker of the base `main-2`
        self.gh.branches[other] = "base0"
        self.check("completed", "success")
        self.watch()
        self.assertEqual(self.wakes(), [])
        self.check("in_progress", None)
        self.queue()
        self.assertIn(self.MARKER, self.gh.branches)   # the other marker does not stand in for this one
        self.assertIn(other, self.gh.branches)

    def test_a_timed_out_freeze_wakes_the_queue(self):
        self.running_for(60)
        self.assertEqual([r["decision"] for r in self.queue()], ["wait"])
        self.watch()   # below freeze_timeout_minutes (90): still frozen
        self.assertEqual(self.wakes(), [])
        self.running_for(100)
        self.assertEqual(self.watch()[0], 0)
        self.assertEqual((self.wakes(), self.wake_inputs()), ([self.WAKE], [{}]))
        self.assertNotIn(self.MARKER, self.gh.branches)

    def test_a_run_at_exactly_the_freeze_timeout_is_still_frozen(self):
        self.queue()
        self.running_for(90)   # freeze_timeout_minutes
        self.watch()
        self.assertEqual(self.wakes(), [])
        self.assertIn(self.MARKER, self.gh.branches)

    def test_a_timed_out_freeze_with_a_re_run_pending_does_not_wake(self):
        """#425: one run failed for the first time, another is stuck past the freeze timeout."""
        self.queue()
        self.running_for(100)
        self.cfg["tested_checks"] = ["checks", "security"]
        self.cfg["check_workflows"] = ["checks.yml", "security.yml"]
        self.gh.add_run("base0", "main", False)
        run, job = self.gh.runs["base0"][1]
        run.update(workflow_id=2, path=".github/workflows/security.yml")
        job.update(name="security")
        self.watch()
        self.assertEqual([w for w in self.gh.writes if w[0] == "rerun_failed_jobs"], [("rerun_failed_jobs", run["id"])])
        self.assertEqual(self.wakes(), [])
        self.assertIn(self.MARKER, self.gh.branches)

    def test_a_revert_commit_head_with_open_checks_wakes_at_once(self):
        self.queue()
        self.gh.commits["base0"] = {"commit": {"message": "Revert #41"}, "parents": [{"sha": "p1"}]}
        self.watch()
        self.assertEqual(self.wakes(), [self.WAKE])

    def test_a_timed_out_freeze_without_a_marker_wakes_nothing(self):
        self.running_for(100)
        self.watch()
        self.assertEqual(self.wakes(), [])
        self.assertEqual(self.gh.issues, [])

    def test_a_timed_out_freeze_dry_run_wakes_nothing(self):
        self.queue()
        self.running_for(100)
        self.watch(dry_run=True)
        self.assertEqual(self.wakes(), [])
        self.assertEqual(self.gh.issues, [])

    def test_a_head_the_bot_has_not_checked_yet_does_not_wake(self):
        self.queue()
        self.gh.runs["base0"] = []
        self.gh.commits["base0"] = {"author": BOT_USER, "commit": {"message": "x"}, "parents": []}
        self.watch()
        self.assertEqual(self.wakes(), [])
        self.assertIn(self.MARKER, self.gh.branches)

    def test_ac1_a_wait_on_a_red_frozen_head_is_woken_too(self):
        self.check("completed", "failure")
        self.assertEqual([r["decision"] for r in self.queue()], ["wait"])
        self.check("completed", "success")
        self.watch()
        self.assertEqual(self.wakes(), [self.WAKE])

    def test_ac1_a_known_flake_red_counts_as_settled(self):
        self.queue()
        self.gh.flakes = "checks\n"
        self.check("completed", "failure")
        self.watch()
        self.assertEqual(self.wakes(), [self.WAKE])

    def test_ac1_a_wait_after_a_landing_leaves_the_marker(self):
        self.gh = FakeGh(prs=(3, 5))
        self.check("completed", "success")
        inner = self.gh.dispatch_workflow

        def dispatch_workflow(workflow, ref, inputs=None):   # the checks on main after the landing are only started
            inner(workflow, ref, inputs)
            if ref == "main":
                run, job = self.gh.runs[self.gh.branches["main"]][-1]
                run.update(status="queued", conclusion=None)
                job.update(status="queued", conclusion=None)
        self.gh.dispatch_workflow = dispatch_workflow
        self.assertEqual([r["decision"] for r in self.queue()], ["merged", "wait"])
        self.assertIn(self.MARKER, self.gh.branches)

    def test_ac2_no_pending_wait_no_dispatch(self):
        self.check("completed", "success")
        self.watch()
        self.assertEqual(self.wakes(), [])

    def test_ac2_one_wait_is_woken_once(self):
        self.queue()
        self.check("completed", "success")
        self.watch()
        self.watch()
        self.assertEqual(self.wakes(), [self.WAKE])
        self.assertNotIn(self.MARKER, self.gh.branches)

    def test_ac2_a_frozen_queue_with_no_ready_pr_leaves_no_marker(self):
        self.gh.prs[3]["labels"] = []
        self.queue()
        self.assertEqual(self.gh.markers, [])

    def test_ac2_a_queue_run_that_is_not_frozen_removes_an_old_marker(self):
        self.queue()
        self.check("completed", "success")
        self.queue()
        self.assertNotIn(self.MARKER, self.gh.branches)
        self.watch()
        self.assertEqual(self.wakes(), [])

    def test_ac3_a_failed_dispatch_is_printed_and_tried_again(self):
        self.queue()
        self.check("completed", "success")
        self.gh.fail["dispatch_workflow"] = 403
        code, err = self.watch()
        self.assertEqual(code, 0)
        self.assertIn("waking the queue failed", err)
        self.assertIn(self.MARKER, self.gh.branches)
        del self.gh.fail["dispatch_workflow"]
        self.gh.writes.clear()
        self.watch()
        self.assertEqual(self.wakes(), [self.WAKE])
        self.assertNotIn(self.MARKER, self.gh.branches)

    def test_ac3_without_a_caller_name_the_marker_stays_and_the_log_says_so(self):
        self.queue()
        self.check("completed", "success")
        self.cfg["workflow_ref"] = ""
        self.assertIn("not woken", self.watch()[1])
        self.assertIn(self.MARKER, self.gh.branches)

    def test_a_refused_marker_only_warns(self):
        self.gh.fail["create_branch"] = 403
        self.assertEqual([r["decision"] for r in self.queue()], ["wait"])

    def test_dry_runs_neither_mark_nor_wake(self):
        self.queue(dry_run=True)
        self.assertEqual(self.gh.markers, [])
        self.queue()
        self.check("completed", "success")
        self.watch(dry_run=True)
        self.assertEqual(self.wakes(), [])
        self.assertIn(self.MARKER, self.gh.branches)

    def test_the_caller_file_comes_from_the_actions_variable(self):
        ref = "o/r/.github/workflows/merge-bot.yml@refs/heads/main"
        self.assertEqual(common.load_cfg({**ENV, "GITHUB_WORKFLOW_REF": ref})["workflow_ref"], ref)


class ConfigTest(unittest.TestCase):
    def test_numbers_and_workflow_names_are_validated(self):
        for key, value in (("INPUT_GROUP_SIZE", "x"), ("INPUT_GROUP_SIZE", "0"), ("INPUT_CHECK_WORKFLOWS", "../a.yml")):
            with self.assertRaises(ValueError):
                common.load_cfg({**ENV, key: value})
        self.assertEqual(common.load_cfg(ENV)["group_size"], 1)


class TrunkTest(unittest.TestCase):
    def test_trunk_must_be_true_and_release_is_never_the_base(self):
        self.assertEqual(cfg()["test_prefix"], "main-test/")
        self.assertEqual(cfg(base="staging")["test_prefix"], "staging-test/")
        for env in ({"INPUT_TRUNK": ""}, {"INPUT_TRUNK": "false"}, {"INPUT_TRUNK": "yes"}, {"INPUT_BASE": "release"},
                    {"INPUT_BASE": ""}, {"INPUT_BASE": "a b"}, {"INPUT_BASE": "-x"}):
            with self.assertRaises(ValueError, msg=env):
                common.load_cfg({**ENV, **env})

    def test_there_is_no_sync_action_and_no_sync_secret(self):
        from botvaerk_merge.__main__ import ACTIONS
        self.assertEqual(sorted(ACTIONS), ["queue", "watch"])
        with open(os.path.join(os.path.dirname(__file__), "..", "..", ".github", "workflows", "reusable-merge-bot.yml"),
                  encoding="utf-8") as f:
            text = f.read()
        for gone in ("sync_token", "SYNC_TOKEN", "freeze_while_release_pr_ready", "sync_main"):
            self.assertNotIn(gone, text)

    def test_a_base_that_is_not_a_safe_ref_name_is_refused(self):
        for base in ("a/../b", "main-test/../x", "x.lock", "a/b.lock"):
            with self.assertRaises(ValueError, msg=base):
                common.load_cfg({**ENV, "INPUT_BASE": base})

    def test_a_protected_path_pr_is_refused_by_evaluate_and_in_a_queue_run_and_main_is_untouched(self):
        for path in (".github/workflows/x.yml", "toolkit/botvaerk_merge/pr_rules.py", ".botvaerk/config.json"):
            gh = FakeGh(prs=(3,))
            gh.files = {3: ["src/a.py", path]}
            decision, reasons = bot.evaluate(gh, gh.prs[3], {"target_branches": ["main"], "required_checks": ["gate"],
                                                             "protected_paths": [], "accept_dispatch_runs": True,
                                                             "sleep": lambda s: None, "allow_trunk": True})
            self.assertEqual(decision, "refuse", path)
            self.assertTrue(any("decide how PRs are judged" in r for r in reasons), reasons)
            gh = FakeGh(prs=(3,))
            gh.files = {3: [path]}
            rows = run_queue(gh)
            self.assertEqual([r["decision"] for r in rows], ["refuse"], path)
            self.assertEqual([w for w in made(gh, "move_branch") if w[1] == "main"], [])
            self.assertEqual(made(gh, "merge_branch"), [])
            self.assertEqual(gh.branches["main"], "base0")

    def test_the_default_branch_stays_refused_without_allow_trunk(self):
        gh = FakeGh(prs=(3,))
        decision, _ = bot.evaluate(gh, gh.prs[3], {"target_branches": ["main"], "required_checks": ["gate"],
                                                   "protected_paths": [], "accept_dispatch_runs": True, "sleep": lambda s: None})
        self.assertEqual(decision, "refuse")

    def red_main(self, attempt=1):
        gh = FakeGh(prs=())
        gh.branches["main"] = "m1"
        gh.add_run("m1", "main", False, attempt)
        gh.commits = {"m1": {"commit": {"message": "Merge pull request #41 from o/claude/feat-41-x"},
                             "parents": [{"sha": "p1"}, {"sha": "p2"}]},
                      "p1": {"commit": {"message": "x", "tree": {"sha": "tree-before"}}, "parents": []}}
        return gh

    def watch_main(self, gh):
        with redirect_stdout(StringIO()):
            return watch.run(gh, cfg(), False)

    def test_the_watch_on_main_reruns_once_then_reverts_with_a_normal_commit(self):
        gh = self.red_main(attempt=1)
        self.assertEqual(self.watch_main(gh)["decision"], "rerun")
        self.assertEqual(gh.writes, [("rerun_failed_jobs", gh.runs["m1"][0][0]["id"])])
        gh = self.red_main(attempt=2)
        row = self.watch_main(gh)
        self.assertEqual((row["decision"], row["pr"]), ("revert", 41))
        commit = made(gh, "create_commit")[0]
        self.assertEqual((commit[2], commit[3]), ("tree-before", ["m1"]))
        self.assertEqual(made(gh, "move_branch"), [("move_branch", "main", "revert1", False)])
        self.assertTrue(any(w[:2] == ("add_comment", 41) for w in gh.writes))
        self.assertIn(("add_labels", 41, ["merge:reverted"]), gh.writes)
        self.assertTrue(made(gh, "dispatch_workflow"))
        self.assertEqual(made(gh, "merge_branch"), [])

    def test_an_owner_squash_commit_on_main_is_reported_not_reverted(self):
        gh = self.red_main(attempt=2)
        gh.commits["m1"] = {"commit": {"message": "Fix the thing (#41)"}, "parents": [{"sha": "p1"}]}
        row = self.watch_main(gh)
        self.assertEqual(row["decision"], "report")
        self.assertEqual(made(gh, "move_branch", "create_commit"), [])
        self.assertEqual(gh.branches["main"], "m1")

    def test_stale_main_test_branches_are_removed(self):
        gh = FakeGh(prs=())
        gh.branches["main-test/old"] = "x"
        run_queue(gh)
        self.assertNotIn("main-test/old", gh.branches)


class LandGuardTest(unittest.TestCase):
    """The last guards before base is written."""

    def assert_nothing_landed(self, gh):
        self.assertEqual(made(gh, "move_branch", "close_pr"), [])
        self.assertEqual(gh.branches["main"], "base0")

    def test_a_head_that_changed_while_the_group_was_tested_is_not_landed(self):
        gh = FakeGh(prs=(3,))
        inner = gh.dispatch_workflow

        def dispatch_workflow(workflow, ref, inputs=None):   # a push to the PR while the checks run
            inner(workflow, ref, inputs)
            gh.prs[3]["head"] = {**gh.prs[3]["head"], "sha": "h03"}   # the gate is green on the new head too
        gh.dispatch_workflow = dispatch_workflow
        self.assertNotIn("merged", [r["decision"] for r in run_queue(gh)])
        self.assert_nothing_landed(gh)

    def sync_exempt_from(self, first_call):
        """bot.evaluate marks the PR as a pure sync PR (no protected-path rule) from its `first_call`th call on."""
        real, calls = bot.evaluate, []

        def evaluate(forge, pr, c):
            out = real(forge, pr, c)
            calls.append(1)
            if len(calls) >= first_call:
                pr["_sync_exempt"] = True
            return out
        return mock.patch.object(bot, "evaluate", evaluate)

    def test_the_queue_refuses_a_sync_pr(self):
        gh = FakeGh(prs=(3,))
        with self.sync_exempt_from(1):
            rows = run_queue(gh)
        self.assertEqual([r["decision"] for r in rows], ["refuse"])
        self.assertIn("sync PR", rows[0]["reasons"][0])
        self.assertEqual(made(gh, "merge_branch"), [])
        self.assert_nothing_landed(gh)

    def test_land_refuses_a_pr_that_became_a_sync_pr(self):
        gh = FakeGh(prs=(3,))
        with self.sync_exempt_from(2):
            self.assertNotIn("merged", [r["decision"] for r in run_queue(gh)])
        self.assert_nothing_landed(gh)

    def test_a_head_whose_group_trailer_does_not_end_with_its_own_pr_is_not_reverted(self):
        gh = FakeGh(prs=())
        gh.commits = {"m1": {"commit": {"message": "Merge pull request #41 from o/claude/feat-41-x\n\nT\n\nMerge-group: 41,42"},
                             "parents": [{"sha": "p1"}, {"sha": "p2"}]},
                      "p1": {"commit": {"message": "x", "tree": {"sha": "tree-before"}}, "parents": []}}
        numbers, tree, why, _ = watch.revert_plan(gh, cfg(), "m1")
        self.assertEqual((numbers, tree), ([], None))
        self.assertIn("not the last merge", why)


class TrunkCloseIssuesTest(unittest.TestCase):
    """A ref update closes no issues by itself: the trunk queue closes the ones the landed PR names."""

    def gh(self, body="Closes #9", head_moves=False):
        gh = FakeGh(prs=(3,))
        gh.branches = {"main": "base0"}
        gh.prs[3]["base"]["ref"] = "main"
        gh.prs[3]["body"] = body
        gh.issue_state = {9: {"state": "open"}, 10: {"state": "closed"}, 11: {"state": "open", "pull_request": {"url": "x"}}}

        def get_issue(number):
            if number not in gh.issue_state:
                raise ForgeError(404, "not found")
            return gh.issue_state[number]

        def close_issue(number, reason="completed"):
            gh._write("close_issue", number, reason)
            gh.issue_state[number]["state"] = "closed"

        real_move = gh.move_branch

        def move_branch(branch, sha, force=False):
            real_move(branch, sha, force)
            if head_moves:
                gh.prs[3].update(merged=False, state="open", head={**gh.prs[3]["head"], "sha": "moved"})

        gh.get_issue, gh.close_issue, gh.move_branch = get_issue, close_issue, move_branch
        return gh

    def run_trunk(self, gh):
        return run_queue(gh)

    def issue_writes(self, gh, number=9):
        return [w for w in gh.writes if w[0] == "close_issue" or (w[0] == "add_comment" and w[1] != 3)]

    def test_ac1_the_named_issue_is_closed_as_completed_with_a_comment_linking_the_pr(self):
        gh = self.gh()
        self.assertEqual([r["decision"] for r in self.run_trunk(gh)], ["merged"])
        self.assertEqual(gh.issue_state[9]["state"], "closed")
        self.assertEqual(made(gh, "close_issue"), [("close_issue", 9, "completed")])
        comment = next(w for w in made(gh, "add_comment") if w[1] == 9)
        self.assertIn("https://github.com/o/r/pull/3", comment[2])

    def test_ac1_a_pr_closed_by_the_bot_because_github_did_not_mark_it_merged_closes_its_issues_too(self):
        gh = self.gh()
        gh.auto_merged = False
        self.run_trunk(gh)
        self.assertEqual(gh.issue_state[9]["state"], "closed")

    def test_ac2_closed_pr_and_missing_issues_are_skipped_and_land_still_returns_the_prs(self):
        gh = self.gh(body="Closes #10\nFixes #11\nResolves #12\nCloses #9")
        self.assertEqual([r["decision"] for r in self.run_trunk(gh)], ["merged"])
        written = self.issue_writes(gh)
        self.assertTrue(all(w[1] == 9 for w in written), written)
        self.assertEqual(gh.issue_state[9]["state"], "closed")

    def test_ac3_a_pr_left_open_because_its_head_moved_closes_nothing(self):
        gh = self.gh(head_moves=True)
        gh.auto_merged = False
        self.run_trunk(gh)
        self.assertEqual(gh.issue_state[9]["state"], "open")
        self.assertFalse(self.issue_writes(gh))

    def test_ac4_a_close_failure_only_warns_and_the_pr_is_still_merged(self):
        gh = self.gh()
        gh.fail["close_issue"] = 500
        err = StringIO()
        with redirect_stderr(err), redirect_stdout(StringIO()):
            rows = tested_merge.run(gh, cfg(), False)
        self.assertEqual([r["decision"] for r in rows], ["merged"])
        self.assertIn("closing issue #9 failed", err.getvalue())


class QueueTest(unittest.TestCase):
    def merged(self, rows):
        return [r["pr"] for r in rows if r["decision"] == "merged"]

    def test_green_prs_land_one_by_one_oldest_first_and_the_temp_branch_is_deleted(self):
        gh = FakeGh()
        rows = run_queue(gh)
        self.assertEqual(self.merged(rows), [3, 5, 8])
        self.assertFalse(made(gh, "merge_pr"), "the PR merge API is never used: it could merge onto a moved base")
        self.assertEqual([b for b in gh.branches if b.startswith("main-test/")], [])
        self.assertTrue(all(w[1].startswith("main-test/") for w in made(gh, "create_branch")))
        self.assertEqual(len(made(gh, "move_branch", "close_pr")), 3)
        self.assertTrue(all(w[:2] == ("move_branch", "main") and w[3] is False for w in made(gh, "move_branch", "close_pr")))

    def test_the_landed_commit_is_the_tested_tip_with_githubs_merge_message(self):
        gh = FakeGh(prs=(3, 5))
        run_queue(gh, group_size=2)
        tested = [w[2] for w in made(gh, "merge_branch")]
        self.assertEqual(tested, ["h3", "h5"])
        self.assertEqual([m.splitlines()[0] for m in gh.messages],
                         ["Merge pull request #3 from o/claude/feat-3-x", "Merge pull request #5 from o/claude/feat-5-x"])
        self.assertTrue(all(m.endswith("Merge-group: 3,5") for m in gh.messages))
        self.assertEqual(plan.revert_target({"commit": {"message": gh.messages[1]}, "parents": [1, 2]}), (5, ""))
        patch, = made(gh, "move_branch", "close_pr")
        runs_on = [sha for sha, rs in gh.runs.items() if rs and rs[0][0]["head_branch"] == "main-test/3-5"]
        self.assertEqual([patch[2]], runs_on)   # base was advanced to the sha the checks ran on

    def test_prs_github_did_not_mark_merged_are_commented_and_closed(self):
        gh = FakeGh(prs=(3,))
        gh.auto_merged = False
        self.assertEqual(self.merged(run_queue(gh)), [3])
        self.assertEqual(gh.prs[3]["state"], "closed")
        self.assertTrue(any(w[1] == 3 and "closes it" in w[2] for w in made(gh, "add_comment")))

    def test_a_pr_marked_merged_late_is_not_closed(self):
        gh = FakeGh(prs=(3,))
        gh.auto_merged = 4   # GitHub shows merged:false on the first reads
        self.assertEqual(self.merged(run_queue(gh)), [3])
        self.assertTrue(gh.prs[3]["merged"])
        self.assertFalse(made(gh, "close_pr"))
        self.assertFalse([w for w in made(gh, "add_comment") if w[1] == 3])

    def test_a_pr_with_new_commits_after_landing_is_only_commented(self):
        gh = FakeGh(prs=(3,))
        gh.auto_merged = False
        inner = gh.move_branch

        def move_branch(branch, sha, force=False):
            gh.prs[3]["head"] = {**gh.prs[3]["head"], "sha": "h30"}
            return inner(branch, sha, force)
        gh.move_branch = move_branch
        self.assertEqual(self.merged(run_queue(gh)), [3])
        self.assertEqual(gh.prs[3]["state"], "open")
        self.assertFalse(made(gh, "close_pr"))
        self.assertTrue([w for w in made(gh, "add_comment") if w[1] == 3])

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
        self.assertFalse(made(gh, "close_pr"))

    def test_a_pr_that_fails_the_recheck_lands_nothing_of_its_group(self):
        gh = FakeGh(prs=(3, 5))
        inner = gh.dispatch_workflow

        def dispatch_workflow(workflow, ref, inputs=None):
            gh.prs[5]["head"]["sha"] = "h6"
            return inner(workflow, ref, inputs)
        gh.dispatch_workflow = dispatch_workflow
        self.assertEqual(self.merged(run_queue(gh, group_size=2)), [])
        self.assertFalse(made(gh, "move_branch", "close_pr"))
        self.assertEqual(gh.branches["main"], "base0")

    def test_a_red_pr_is_refused_and_the_others_still_land(self):
        gh = FakeGh(bad={5})
        rows = run_queue(gh)
        self.assertEqual(self.merged(rows), [3, 8])
        self.assertEqual([r["pr"] for r in rows if r["decision"] == "refuse"], [5])
        self.assertTrue(any("failed" in w[2] for w in made(gh, "add_comment") if w[1] == 5))
        self.assertIn(("remove_label", 5, "merge:ready"), gh.writes)

    def test_a_red_group_is_split_into_halves(self):
        gh = FakeGh(prs=(1, 2, 3, 4), bad={3})
        rows = run_queue(gh, group_size=4)
        self.assertEqual(self.merged(rows), [1, 2, 4])
        tested = [w[1] for w in made(gh, "create_branch")]
        self.assertEqual([t.removeprefix("main-test/") for t in tested], ["1-2-3-4", "1-2", "3-4", "3", "4"])

    def test_a_conflict_isolates_the_conflicting_pr(self):
        gh = FakeGh(prs=(1, 2), conflict={2})
        rows = run_queue(gh, group_size=2)
        self.assertEqual(self.merged(rows), [1])
        self.assertEqual([r["pr"] for r in rows if r["decision"] == "refuse"], [2])

    def test_a_409_refusal_quotes_githubs_message_safely(self):
        body = '{"message": "Head `x` by @someone\\ncannot merge ' + "y" * 300 + '", "documentation_url": "u"}'
        for raw, said in ((body, "Head x by someone cannot merge yyy"), ("gh: Merge conflict (HTTP 409)", "gh: Merge conflict")):
            class Gh(FakeGh):
                def merge_branch(self, base, head, message):
                    raise ForgeError(409, raw)

            rows = run_queue(Gh(prs=(1,)))
            reason = " ".join(rows[0]["reasons"])
            self.assertIn("conflicts with `main`", reason)
            self.assertIn("GitHub answered 409: `" + said, reason)
            self.assertNotIn("@", reason)
            self.assertNotIn("documentation_url", reason)
            self.assertLess(len(reason), 320)

    def test_the_label_is_only_a_request(self):
        gh = FakeGh(prs=(3, 5))
        gh.prs[3]["labels"] = []                       # no label: not queued
        gh.changed = ".github/workflows/x.yml"
        rows = run_queue(gh)
        self.assertEqual(self.merged(rows), [])
        self.assertFalse(made(gh, "move_branch", "close_pr"))
        self.assertIn("5", [str(r["pr"]) for r in rows if r["decision"] == "refuse"])

    def test_a_draft_or_a_missing_gate_is_never_tested(self):
        gh = FakeGh(prs=(3,))
        gh.prs[3]["draft"] = True
        rows = run_queue(gh)
        self.assertEqual(rows[0]["decision"], "refuse")
        self.assertFalse(made(gh, "create_branch"))

    def test_nothing_is_merged_when_next_moved_during_the_test(self):
        gh = FakeGh(prs=(3,))
        inner = gh.dispatch_workflow

        def dispatch_workflow(workflow, ref, inputs=None):
            gh.branches["main"] = "moved"
            return inner(workflow, ref, inputs)
        gh.dispatch_workflow = dispatch_workflow
        self.assertEqual(self.merged(run_queue(gh)), [])
        self.assertEqual(gh.branches["main"], "moved")   # the atomic ref update failed, nothing was forced
        self.assertFalse([w for w in made(gh, "move_branch") if w[3]])

    def test_stale_test_branches_are_removed_first(self):
        gh = FakeGh(prs=())
        gh.branches["main-test/old"] = "x"
        run_queue(gh)
        self.assertNotIn("main-test/old", gh.branches)

    def test_dry_run_sends_no_write(self):
        gh = FakeGh()
        rows = tested_merge.run(gh, cfg(), True)
        self.assertEqual([r["decision"] for r in rows], ["merge"] * 3)
        self.assertFalse(gh.writes)

    def test_a_check_that_never_finishes_is_red_after_the_timeout(self):
        gh = FakeGh(prs=(3,))
        gh.add_run = lambda sha, branch, ok, attempt=1: None   # the dispatch starts nothing
        rows = run_queue(gh, timeout_minutes=1)
        self.assertEqual(rows[0]["decision"], "refuse")
        self.assertIn("did not finish", rows[0]["reasons"][0])


class WatchTest(unittest.TestCase):
    def red_next(self, attempt=1, flakes=""):
        gh = FakeGh(prs=())
        gh.branches["main"] = "m1"
        gh.add_run("m1", "main", False, attempt)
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
        self.assertEqual(gh.writes, [("rerun_failed_jobs", gh.runs["m1"][0][0]["id"])])

    def test_red_after_the_rerun_is_reverted_with_a_normal_commit(self):
        gh = self.red_next(attempt=2)
        row = self.watch(gh)
        self.assertEqual((row["decision"], row["pr"]), ("revert", 41))
        commit = made(gh, "create_commit")[0]
        self.assertEqual((commit[2], commit[3]), ("tree-before", ["m1"]))
        self.assertEqual(made(gh, "move_branch"), [("move_branch", "main", "revert1", False)])
        self.assertIn(41, [w[1] for w in made(gh, "add_comment")])
        self.assertIn(("add_labels", 41, ["merge:reverted"]), gh.writes)

    def test_the_flake_file_is_read_from_the_default_branch(self):
        gh = self.red_next(attempt=2, flakes="checks\n")
        self.watch(gh)
        reads = [r for r in gh.reads if r[0] == "file_text"]
        self.assertEqual(reads, [("file_text", ".botvaerk/flakes.txt", "main")])

    def test_the_revert_commit_gets_the_checks_dispatched_on_the_new_head(self):
        gh = self.red_next(attempt=2)
        self.watch(gh)
        order = [w[0] for w in gh.writes]
        self.assertLess(order.index("move_branch"), order.index("dispatch_workflow"))

    def test_a_red_group_is_reverted_as_a_whole_so_no_culprit_stays(self):
        gh = self.red_next(attempt=2)
        trailer = "\n\nT\n\nMerge-group: 41,42,43"
        gh.commits = {
            "m1": {"commit": {"message": "Merge pull request #43 from o/b" + trailer}, "parents": [{"sha": "m2"}, {"sha": "x"}]},
            "m2": {"commit": {"message": "Merge pull request #42 from o/b" + trailer}, "parents": [{"sha": "m3"}, {"sha": "x"}]},
            "m3": {"commit": {"message": "Merge pull request #41 from o/b" + trailer}, "parents": [{"sha": "p1"}, {"sha": "x"}]},
            "p1": {"commit": {"message": "x", "tree": {"sha": "tree-before-group"}}, "parents": []}}
        row = self.watch(gh)
        self.assertEqual((row["decision"], row["prs"]), ("revert", [41, 42, 43]))
        commit = made(gh, "create_commit")[0]
        self.assertEqual((commit[2], commit[3]), ("tree-before-group", ["m1"]))
        self.assertEqual(sorted(w[1] for w in made(gh, "add_comment")), [41, 42, 43])
        self.assertEqual(len(made(gh, "add_labels")), 3)

    def test_a_group_whose_merges_are_not_all_on_top_is_reported_not_reverted(self):
        gh = self.red_next(attempt=2)
        trailer = "\n\nT\n\nMerge-group: 41,43"
        gh.commits["m1"]["commit"]["message"] = "Merge pull request #43 from o/b" + trailer
        gh.commits["p1"] = {"commit": {"message": "Fix by hand"}, "parents": [{"sha": "q"}, {"sha": "x"}]}
        self.assertEqual(self.watch(gh)["decision"], "report")
        only_issue(self, gh)

    def test_known_flakes_are_never_reverted(self):
        gh = self.red_next(attempt=2, flakes="checks  # slow\n")
        self.assertEqual(self.watch(gh)["decision"], "flake")
        self.assertFalse(gh.writes)

    def test_a_head_that_is_not_a_pr_merge_is_reported_not_reverted(self):
        gh = self.red_next(attempt=2)
        gh.commits["m1"]["commit"]["message"] = "Fix by hand"
        row = self.watch(gh)
        self.assertEqual(row["decision"], "report")
        only_issue(self, gh)

    def test_green_does_nothing(self):
        gh = self.red_next()
        gh.runs["m1"] = []
        gh.add_run("m1", "main", True)
        self.assertEqual(self.watch(gh)["decision"], "ok")
        self.assertFalse(gh.writes)

    def test_a_person_dispatch_is_ignored_so_the_bot_waits(self):
        gh = self.red_next()
        gh.runs["m1"][0][0]["actor"] = {"login": "someone"}
        self.assertEqual(self.watch(gh)["decision"], "wait")


class WatchRerunAtOnceTest(unittest.TestCase):
    """#366: a first failure is re-run at once, even while another check run on the head is still going."""

    def head(self, *runs):
        """runs: (workflow file, status, conclusion or None, attempt, required job name)."""
        gh = FakeGh(prs=())
        gh.branches["main"] = "m1"
        for wf, status, conclusion, attempt, job in runs:
            gh.add_run("m1", "main", conclusion == "success", attempt)
            run, jobs = gh.runs["m1"][-1]
            run.update(status=status, conclusion=conclusion, path=f".github/workflows/{wf}")
            run["workflow_id"] = len(gh.runs["m1"])
            jobs.update(name=job, status=status, conclusion=conclusion)
        gh.commits = {"m1": {"commit": {"message": "Merge pull request #41 from o/claude/feat-41-x"},
                             "parents": [{"sha": "p1"}, {"sha": "p2"}]},
                      "p1": {"commit": {"message": "x", "tree": {"sha": "tree-before"}}, "parents": []}}
        return gh

    def reruns(self, gh):
        return [w[1] for w in made(gh, "rerun_failed_jobs")]

    def state(self, gh):
        return common.commit_state(gh, "m1", "main", ["checks", "security"], ["checks.yml", "security.yml"])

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
        self.assertFalse(made(gh, "move_branch"))   # nothing reverted

    def test_a_run_already_re_run_is_waited_for_while_another_run_goes_on(self):
        gh = self.head(("security.yml", "completed", "failure", 2, "security"), ("checks.yml", "in_progress", None, 1, "checks"))
        self.assertEqual(self.run_watch(gh)["decision"], "wait")
        self.assertFalse(gh.writes)

    def test_a_re_run_in_flight_is_never_reverted(self):
        gh = self.head(("security.yml", "in_progress", None, 2, "security"), ("checks.yml", "completed", "failure", 2, "checks"))
        self.assertEqual(self.run_watch(gh)["decision"], "wait")
        self.assertFalse(gh.writes)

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
        self.assertFalse(gh.writes)


class WatchHeadWithoutRunTest(unittest.TestCase):
    """A head the bot has no run on: dispatch or wait, never twice."""

    def test_an_unchecked_fresh_landing_is_left_to_the_queue(self):
        gh = FakeGh(prs=())   # the queue just landed: a head with no bot run on it yet
        gh.branches["main"], gh.compare_result = "fresh", {"status": "diverged"}
        gh.commits["fresh"] = {"commit": {"message": "Merge pull request #3 from o/b",
                                          "committer": {"date": "2026-01-01T11:59:00Z"}}, "parents": [{"sha": "a"}, {"sha": "b"}]}
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.assertEqual(watch.main(gh, cfg(), False), 0)
        self.assertFalse(gh.writes)   # no dispatch (the queue does that)

    def test_a_queue_landing_with_an_old_commit_date_is_not_dispatched(self):
        """The merge commit was built on main-test before the checks ran (old date); it just reached next, green there."""
        for author, message in (({"login": "github-actions[bot]"}, "Merge pull request #3 from o/b"),
                                (None, "Merge pull request #3 from o/b\n\nT\n\nMerge-group: 3")):
            gh = FakeGh(prs=())
            gh.branches["main"], gh.compare_result = "landed", {"status": "diverged"}
            gh.commits["landed"] = {"author": author, "commit": {"message": message, "committer": {"date": "2026-01-01T11:00:00Z"}},
                                    "parents": [{"sha": "a"}, {"sha": "b"}]}
            gh.add_run("landed", "main-test/3", True)
            with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                self.assertEqual(watch.main(gh, cfg(), False), 0)
            self.assertFalse(gh.writes)

    def test_a_warning_when_no_bot_run_and_no_check_workflows(self):
        gh = FakeGh(prs=())
        gh.branches["main"] = "fresh"
        gh.commits["fresh"] = {"commit": {"message": "Merge pull request #3 from o/b",
                                          "committer": {"date": "2026-01-01T11:59:00Z"}}, "parents": [{"sha": "a"}, {"sha": "b"}]}
        err = StringIO()
        with redirect_stdout(StringIO()), redirect_stderr(err):
            watch.main(gh, {**cfg(), "check_workflows": []}, False)
        self.assertIn("no check_workflows", err.getvalue())

    def test_an_old_head_with_no_bot_run_gets_checks_once(self):
        gh = FakeGh(prs=())
        gh.branches["main"], gh.compare_result = "old", {"status": "diverged"}
        gh.commits["old"] = {"author": {"login": "dad"}, "commit": {"message": "Merge pull request #3 from o/b",
                                        "committer": {"date": "2026-01-01T11:00:00Z"}}, "parents": [{"sha": "a"}, {"sha": "b"}]}
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            watch.main(gh, cfg(), False)
            self.assertEqual(gh.writes, [("dispatch_workflow", "checks.yml", "main")])
            watch.main(gh, cfg(), False)   # the dispatched run finished green (the fake completes it at once)
        self.assertEqual(len(made(gh, "dispatch_workflow")), 1)

    def test_the_frozen_too_long_alert_is_not_repeated_by_later_runs(self):
        gh = WatchTest().red_next()
        gh.runs["m1"] = []
        gh.add_run("m1", "main", True, created="2026-01-01T09:00:00Z")
        run, job = gh.runs["m1"][0]
        run.update(status="queued", conclusion=None)
        job.update(status="queued", conclusion=None)
        clock = [datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)]
        c = cfg()
        c["now"] = lambda: clock[0]
        c["freeze_timeout_minutes"] = 500
        c["timeout_minutes"] = 45
        for minute in (0, 10, 20, 30):
            clock[0] = datetime(2026, 1, 1, 12, minute, tzinfo=timezone.utc)
            with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                tested_merge.run(gh, c, False)
        self.assertEqual(len(gh.issues), 1)
        self.assertFalse(gh.issues[0].get("comments"))


class RevertWriteFailureTest(unittest.TestCase):
    """A plannable revert whose write fails every time must not freeze next forever."""

    def failing(self, prs=(3, 5), kind="create_commit"):
        gh = WatchTest().red_next(attempt=2)
        gh.prs = FakeGh(prs=prs).prs
        gh.fail = {kind: 500} if kind else {}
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
        self.assertEqual(gh.issues[0]["title"], "base is red: m1")
        self.assertIn("<!-- merge-revert-failed: m1 -->", gh.issues[0]["body"])
        self.assertFalse([w for w in gh.writes if (w[0] in ("add_comment", "add_labels") and w[1] == 41)
                                  or w[0] in ("move_branch", "close_pr")])

    def test_the_next_runs_let_only_the_unblock_pr_land(self):
        gh = self.failing(prs=(3, 5))
        self.watch(gh)
        text = "main is red and the watch failed to revert it (see the issue base is red: m1); only a PR with the label merge:unblock (the repair) lands"
        rows = run_queue(gh)
        self.assertEqual([(r["decision"], r["reasons"]) for r in rows], [("wait", [text])])
        gh.prs[5]["labels"].append({"name": "merge:unblock"})
        rows = run_queue(gh)
        self.assertEqual([(r.get("pr"), r["decision"]) for r in rows], [(None, "wait"), (5, "merged"), (3, "merged")])

    def test_a_closed_issue_removes_the_marker_and_the_freeze_returns(self):
        gh = self.failing(prs=(3,))
        self.watch(gh)
        gh.issues.clear()
        self.assertEqual([r["decision"] for r in run_queue(gh)], ["wait"])
        self.assertIn("waiting for the watch", run_queue(gh)[0]["reasons"][0])

    def test_a_ref_update_that_lost_a_race_is_not_a_failure(self):
        gh = self.failing(kind=None)

        def moved(branch, sha, force=False):
            gh.branches["main"] = "other"
            raise ForgeError(422, "not a fast forward")
        gh.move_branch = moved
        row, code = self.watch(gh)
        self.assertEqual((row["decision"], code, gh.issues), ("wait", 0, []))

    def test_a_report_comments_on_the_open_issue_once(self):
        gh = WatchTest().red_next(attempt=2)
        gh.commits["m1"]["commit"]["message"] = "Fix by hand"
        gh.issues = [{"number": 9, "title": "base is red: m1", "body": "old", "user": BOT_USER, "labels": [{"name": "merge-red"}]}]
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
        gh.add_run("m1", "main", not running and True, attempt, created="2026-01-01T%02d:%02d:00Z" % divmod(720 - minutes, 60))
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
        self.assertIn("main is red, waiting for the watch", gh.issues[0]["body"])

    def test_dry_run_reports_nothing(self):
        gh = self.head(100)
        gh.dry_run = True
        tested_merge.run(gh, cfg(), True)
        self.assertEqual(gh.issues, [])
        self.assertFalse(gh.writes)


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
        self.assertFalse(made(gh, *LANDING_WRITES))
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.assertEqual(tested_merge.main(gh, cfg(), False), 0)

    def test_a_red_head_with_a_pending_revert_lands_nothing(self):
        self.assert_waits(self.frozen(), "main is red, waiting for the watch")

    def test_a_red_head_the_watch_will_rerun_lands_nothing(self):
        self.assert_waits(self.frozen(attempt=1), "main is red, waiting for the watch")

    def test_running_checks_of_the_head_lands_nothing(self):
        gh = self.frozen()
        gh.runs["m1"] = []
        gh.add_run("m1", "main", True)
        run, job = gh.runs["m1"][0]
        run.update(status="in_progress", conclusion=None)
        job.update(status="in_progress", conclusion=None)
        self.assert_waits(gh, "main is still being checked, waiting for the checks")

    def test_a_revert_commit_that_is_being_verified_is_normal(self):
        gh = self.frozen()
        gh.runs["m1"] = []
        gh.add_run("m1", "main", True)
        run, job = gh.runs["m1"][0]
        run.update(status="in_progress", conclusion=None)
        job.update(status="in_progress", conclusion=None)
        gh.commits["m1"] = {"commit": {"message": "Revert #41\n\nThis reverts x"}, "parents": [{"sha": "p1"}]}
        self.assertEqual([r["pr"] for r in self.rows(gh) if r["decision"] == "merged"], [3])

    def test_a_green_head_lands_normally(self):
        gh = self.frozen()
        gh.runs["m1"] = []
        gh.add_run("m1", "main", True)
        self.assertEqual([r["pr"] for r in self.rows(gh) if r["decision"] == "merged"], [3])

    def test_a_head_nothing_was_dispatched_on_is_not_frozen(self):
        gh = FakeGh(prs=(3,))
        self.assertEqual([r["pr"] for r in self.rows(gh) if r["decision"] == "merged"], [3])

    def test_a_known_flake_does_not_freeze(self):
        gh = self.frozen(flakes="checks\n")
        self.assertEqual([r["pr"] for r in self.rows(gh) if r["decision"] == "merged"], [3])

    def test_red_and_not_revertible_lets_only_the_unblock_pr_land(self):
        text = "main is red and the watch cannot revert it; only a PR with the label merge:unblock (the repair) lands"
        self.assert_waits(self.frozen(revertible=False), text)
        gh = self.frozen(revertible=False, prs=(3, 5))
        gh.prs[5]["labels"].append({"name": "merge:unblock"})
        rows = self.rows(gh)
        self.assertEqual([(r.get("pr"), r["decision"]) for r in rows], [(None, "wait"), (5, "merged"), (3, "merged")])

    def test_the_unblock_label_does_not_help_while_the_watch_can_still_revert(self):
        self.assert_waits(self.frozen(label="merge:unblock"), "main is red, waiting for the watch")

    def test_the_queue_stops_after_a_landing_until_its_checks_are_green(self):
        gh = FakeGh(prs=(3, 5))
        add_run = gh.add_run
        gh.add_run = lambda sha, branch, ok, attempt=1: add_run(sha, branch, ok, attempt) if branch != "main" else None
        rows = run_queue(gh)   # the checks on next are dispatched but not visible yet after the landing
        self.assertEqual([(r.get("pr"), r["decision"]) for r in rows], [(3, "merged"), (None, "wait")])

    def test_dry_run_reads_only(self):
        gh = self.frozen()
        self.assertEqual([r["decision"] for r in tested_merge.run(gh, cfg(), True)], ["wait"])
        self.assertFalse(gh.writes)


class UnseenHeadTest(unittest.TestCase):
    """A person merged into next and dispatched the check workflows: the bot has other runs on the head (all green), but none
    of the workflows that carry `checks`. That is no verdict, not red; the watch starts the checks once."""

    def person_merged(self, prs=(3,), created="2026-01-01T11:50:00Z"):
        gh = WatchTest().red_next()
        gh.runs["m1"] = []
        gh.add_run("m1", "main", True, created=created)   # a light check the bot dispatched: another workflow, another job
        run, job = gh.runs["m1"][0]
        run.update(workflow_id=2, path=".github/workflows/other.yml")
        job["name"] = "light"
        gh.add_run("m1", "main", False)   # pr-checks the person dispatched: ignored, whatever it concluded
        gh.runs["m1"][1][0].update(actor={"login": "someone"}, triggering_actor={"login": "someone"})
        gh.prs = FakeGh(prs=prs).prs
        return gh

    def watch(self, gh):
        with redirect_stdout(StringIO()):
            return watch.run(gh, cfg(), False)

    def dispatches(self, gh):
        return made(gh, "dispatch_workflow")

    def test_the_state_is_no_verdict_not_red(self):
        st = common.commit_state(self.person_merged(), "m1", "main", ["checks"], ["checks.yml"])
        self.assertEqual((st["state"], st["unchecked"], st["seen"]), (plan.WAIT, ["checks.yml"], True))
        self.assertIn("watch starts the checks", st["reasons"][0])
        old = common.commit_state(self.person_merged(), "m1", "main", ["checks"])   # without the workflows: unchanged
        self.assertEqual((old["state"], old["unchecked"]), (plan.RED, []))

    def test_the_watch_dispatches_the_checks_on_base_once(self):
        gh = self.person_merged()
        self.assertEqual(self.watch(gh)["decision"], "dispatch")
        self.assertEqual([w[1:] for w in self.dispatches(gh)], [("checks.yml", "main")])
        self.assertEqual(len(gh.writes), 1)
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
        self.assertFalse(gh.writes)

    def test_the_queue_waits_for_the_verdict_then_lands(self):
        gh = self.person_merged()
        rows = run_queue(gh)
        self.assertEqual([(r["decision"], r["reasons"]) for r in rows],
                         [("wait", ["main has no bot verdict yet, waiting for the watch to start the checks"])])
        self.assertFalse(made(gh, *LANDING_WRITES))
        self.watch(gh)
        run, job = gh.runs["m1"][-1]   # the dispatched checks are running
        run.update(status="in_progress", conclusion=None)
        job.update(status="in_progress", conclusion=None)
        self.assertEqual([r["reasons"] for r in run_queue(gh)], [["main is still being checked, waiting for the checks"]])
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
        self.assertFalse(made(gh, *BRANCH_WRITES, "rerun_failed_jobs"))   # no revert, no re-run
        self.assertEqual(len(gh.issues), 1)
        self.assertIn("missing from finished bot runs", gh.issues[0]["body"])

    def test_a_missing_job_freezes_like_not_revertible_so_the_unblock_pr_lands(self):
        gh = self.typo_head()
        gh.prs = FakeGh(prs=(3, 5)).prs
        gh.prs[5]["labels"].append({"name": "merge:unblock"})
        rows = run_queue(gh)
        self.assertEqual([(r.get("pr"), r["decision"]) for r in rows], [(None, "wait"), (5, "merged"), (3, "merged")])
        self.assertIn("a required job is missing", rows[0]["reasons"][0])

    def test_a_red_without_a_failed_run_is_never_a_rerun_or_a_revert(self):
        gh = WatchTest().red_next()
        gh.runs["m1"][0][1]["name"] = "typo"   # the bot's run succeeded but has no `checks` job
        gh.runs["m1"][0][0]["conclusion"] = "success"
        st = common.commit_state(gh, "m1", "main", ["checks"], ["checks.yml"])
        self.assertEqual((st["state"], st["failed_runs"], st["missing"]), (plan.RED, [], True))
        row = self.watch(gh)
        self.assertEqual(row["decision"], "report")
        self.assertFalse(made(gh, *BRANCH_WRITES, "rerun_failed_jobs"))
        self.assertEqual(len(gh.issues), 1)

    def test_a_dry_run_reports_nothing_for_a_missing_job(self):
        gh = self.typo_head()
        n = len(gh.writes)
        with redirect_stdout(StringIO()):
            self.assertEqual(watch.run(gh, cfg(), True)["decision"], "report")
        self.assertEqual((len(gh.writes), gh.issues), (n, []))

    def test_the_timer_starts_at_the_check_workflow_run_not_at_unrelated_runs(self):
        gh = self.person_merged(created="2026-01-01T09:00:00Z")   # an old light check, 180 minutes, limit 90
        rows = run_queue(gh)   # no check run yet: the freeze holds, the watch has not started the checks
        self.assertEqual([r["decision"] for r in rows], ["wait"])
        self.assertEqual(rows[0]["reasons"], ["main has no bot verdict yet, waiting for the watch to start the checks"])
        self.assertFalse([c for c in gh.writes if "/merges" in c[1]])
        self.assertNotIn("queued or running", "".join(i["body"] for i in gh.issues))   # accurate text: not started yet
        self.assertIn("waiting for the watch to start the checks", gh.issues[0]["body"])
        gh.issues.clear()
        self.watch(gh)   # the checks are dispatched and queued just now
        run, job = gh.runs["m1"][-1]
        run.update(status="queued", conclusion=None, created_at="2026-01-01T11:55:00Z")
        job.update(status="queued", conclusion=None)
        rows = run_queue(gh)
        self.assertEqual([r["decision"] for r in rows], ["wait"])
        self.assertEqual(rows[0]["reasons"], ["main is still being checked, waiting for the checks"])
        self.assertEqual(gh.issues, [])
        run.update(created_at="2026-01-01T09:00:00Z")   # queued for 180 minutes: now it times out, with the real reason
        rows = run_queue(gh)
        self.assertEqual([r.get("pr") for r in rows if r["decision"] == "merged"], [3])
        self.assertIn("queued or running for more than 90 minutes", gh.issues[0]["body"])


class StateTest(unittest.TestCase):
    def test_running_checks_wait_and_a_failure_counts_only_when_nothing_runs(self):
        gh = FakeGh(prs=())
        gh.add_run("s", "main", False)
        gh.add_run("s", "main", True)
        gh.runs["s"][1][0]["workflow_id"], gh.runs["s"][1][0]["status"] = 2, "in_progress"
        gh.runs["s"][1][1].update(status="in_progress", conclusion=None)
        self.assertEqual(common.commit_state(gh, "s", "main", ["checks"])["state"], plan.WAIT)

    def test_only_workflow_dispatch_runs_count_not_pull_request_runs_of_the_same_branch(self):
        gh = FakeGh(prs=())
        gh.add_run("s", "main", True)
        gh.add_run("s", "main", False)
        gh.runs["s"][1][0].update(event="pull_request", workflow_id=2, run_number=99, pull_requests=[{"number": 7}])
        st = common.commit_state(gh, "s", "main", ["checks"])
        self.assertEqual((st["state"], st["failed"], st["failed_runs"]), (plan.GREEN, [], []))
        gh.runs["s"] = [gh.runs["s"][1]]   # a next -> main PR run alone is no evidence
        self.assertEqual(common.commit_state(gh, "s", "main", ["checks"])["state"], plan.WAIT)


if __name__ == "__main__":
    unittest.main()


class IssueTrustTest(unittest.TestCase):
    """The human signal is only trusted when the bot wrote it: label merge-red AND author github-actions[bot]."""

    def api(self, issue):
        gh = WatchTest().red_next(attempt=2)
        gh.issues = [issue]
        return gh

    def issue(self, **kw):
        base = {"number": 9, "title": "base is red: m1", "body": "old", "user": BOT_USER, "labels": [{"name": "merge-red"}]}
        base.update(kw)
        return base

    def test_find_needs_label_and_bot_author_not_the_title_alone(self):
        from botvaerk_merge import report
        self.assertEqual(report.find(self.api(self.issue()), "m1")["number"], 9)
        for bad in (self.issue(labels=[]), self.issue(user={"login": "mallory", "type": "User"}), self.issue(user=None),
                    self.issue(pull_request={})):
            self.assertIsNone(report.find(self.api(bad), "m1"))

    def test_the_failed_marker_is_only_trusted_in_bot_comments(self):
        from botvaerk_merge import report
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
        from botvaerk_merge import report
        gh = self.api(self.issue())
        for lines in (["writing failed: 500"], ["writing failed: 500"], ["writing failed: 502"], ["writing failed: 502"]):
            report.report(gh, cfg(), "m1", lines, write_failed=True)
        self.assertEqual(len(gh.issues[0]["comments"]), 2)
        report.report(gh, cfg(), "m1", ["writing failed: 500"], write_failed=True)
        self.assertEqual(len(gh.issues[0]["comments"]), 3)
