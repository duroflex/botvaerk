"""Tests of botvaerk_release/hotfix.py (#380): PR list, target, landed commit, pick rules (fake git), and plan + pick on a real temp repo."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest

from botvaerk_release import hotfix as hf

REL = "a" * 40
OLD = "b" * 40
FIX = "c" * 40
HEAD = "d" * 40
BASE = "e" * 40


def fake(table):
    """Runner answering by argv prefix (longest first); records calls. Unknown commands fail (rc 1)."""
    calls = []

    def run(argv):
        calls.append(argv)
        key = " ".join(argv)
        for k in sorted(table, key=len, reverse=True):
            if key.startswith(k):
                v = table[k]
                return v if isinstance(v, tuple) else (0, v)
        return 1, ""
    run.calls = calls
    return run


def pr(**kw):
    d = {"number": 7, "merged": True, "base": {"ref": "main"}, "merge_commit_sha": FIX, "head": {"sha": HEAD}, "commits": 1}
    d.update(kw)
    return d


class PrList(unittest.TestCase):
    def test_the_order_is_kept(self):
        self.assertEqual(hf.parse_prs(" 993  985\n"), [993, 985])

    def test_bad_lists_are_refused(self):
        for bad in ("", "  ", "985,993", "#985", "985 x", "-1", "0", "07", "985; rm -rf /", "\u0669", "985 985",
                    " ".join(map(str, range(1, 12)))):
            with self.subTest(bad), self.assertRaises(hf.HotfixError):
                hf.parse_prs(bad)
        self.assertEqual(len(hf.parse_prs(" ".join(map(str, range(1, 11))))), 10)

    def test_branch_name(self):
        self.assertEqual(hf.hotfix_branch([985]), "hotfix/985")
        self.assertEqual(hf.hotfix_branch([993, 1000, 985]), "hotfix/993-985")

    def test_heavy_workflow_names(self):
        self.assertEqual(hf.parse_workflows("pr-checks.yml security.yaml"), ["pr-checks.yml", "security.yaml"])
        for bad in ("", "../x.yml", "a.yml;b", "x.txt", "-f.yml"):
            with self.subTest(bad), self.assertRaises(hf.HotfixError):
                hf.parse_workflows(bad)

    def test_cli(self):
        for argv, want in ((["prs", "985 993"], "985 993\n"), (["workflows", "a.yml b.yml"], '["a.yml", "b.yml"]\n')):
            out = io.StringIO()
            self.assertEqual(hf.main(argv, out=out), 0)
            self.assertEqual(out.getvalue(), want)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(hf.main(["prs", "1 1"], out=io.StringIO()), 1)
        self.assertIn("PR #1 is listed twice", err.getvalue())


class Target(unittest.TestCase):
    def test_the_branch_on_the_release_pointer(self):
        tips = {"origin/releases/2026-12-20": OLD, "origin/releases/2026-12-21": REL}
        self.assertEqual(hf.pick_target(REL, tips), ("releases/2026-12-21", REL))

    def test_an_older_branch_is_not_the_target(self):
        tips = {"releases/2026-12-20": REL, "releases/2026-12-21": OLD}   # the newer branch is cut but not shipped
        self.assertEqual(hf.pick_target(REL, tips)[0], "releases/2026-12-20")

    def test_no_branch_on_the_pointer_fails_closed(self):
        with self.assertRaisesRegex(hf.HotfixError, "no releases/"):
            hf.pick_target(REL, {"releases/2026-12-20": OLD})
        with self.assertRaises(hf.HotfixError):
            hf.pick_target(REL, {})

    def test_the_newest_of_several_on_the_pointer_wins(self):
        tips = {"releases/2026-12-21-9": REL, "releases/2026-12-21-10": REL, "releases/2026-12-22": REL, "releases/2026-12-21": REL}
        self.assertEqual(hf.pick_target(REL, tips)[0], "releases/2026-12-22")
        del tips["releases/2026-12-22"]
        self.assertEqual(hf.pick_target(REL, tips)[0], "releases/2026-12-21-10")

    def test_other_names_and_a_bad_pointer_fail(self):
        with self.assertRaises(hf.HotfixError):
            hf.pick_target(REL, {"hotfix/7": REL, "origin/release": REL, "releases/x": REL})
        for bad in ("", "abc", None, "A" * 40):
            with self.assertRaises(hf.HotfixError):
                hf.pick_target(bad, {"releases/2026-12-21": REL})


class Landed(unittest.TestCase):
    HIST = [("1" * 40, [FIX]), (FIX, [BASE, HEAD]), (BASE, ["2" * 40])]

    def test_the_merge_commit_on_main(self):
        self.assertEqual(hf.landed_commit(pr(), self.HIST), (FIX, [BASE, HEAD]))

    def test_a_commit_not_on_first_parent_history_fails(self):
        with self.assertRaisesRegex(hf.HotfixError, "first-parent"):
            hf.landed_commit(pr(merge_commit_sha="9" * 40, head={"sha": "8" * 40}), self.HIST)
        with self.assertRaises(hf.HotfixError):   # HEAD is only a second parent, not a main commit
            hf.landed_commit(pr(merge_commit_sha=HEAD, head={"sha": "8" * 40}), self.HIST)

    def test_falls_back_to_the_commit_that_merged_the_pr_head(self):
        self.assertEqual(hf.landed_commit(pr(merge_commit_sha="9" * 40), self.HIST)[0], FIX)

    def test_unmerged_or_wrong_base_fails(self):
        with self.assertRaisesRegex(hf.HotfixError, "#7 is not merged"):
            hf.landed_commit(pr(merged=False), self.HIST)
        with self.assertRaisesRegex(hf.HotfixError, "into main"):
            hf.landed_commit(pr(base={"ref": "release"}), self.HIST)

    def test_a_multi_commit_fast_forward_has_no_single_commit(self):
        hist = [(HEAD, [BASE])]
        with self.assertRaisesRegex(hf.HotfixError, "fast-forwarded"):
            hf.landed_commit(pr(merge_commit_sha=HEAD, commits=3), hist)
        self.assertEqual(hf.landed_commit(pr(merge_commit_sha=HEAD, commits=1), hist)[0], HEAD)

    def test_a_squash_commit_with_many_pr_commits_is_fine(self):
        self.assertEqual(hf.landed_commit(pr(merge_commit_sha=FIX, commits=5), [(FIX, [BASE])])[0], FIX)

    def test_an_octopus_is_refused(self):
        with self.assertRaisesRegex(hf.HotfixError, "#7"):
            hf.landed_commit(pr(), [(FIX, [BASE, HEAD, "3" * 40])])


class Rules(unittest.TestCase):
    def test_flags(self):
        self.assertEqual(hf.pick_flags([BASE, HEAD]), ["-m", "1", "-x"])
        self.assertEqual(hf.pick_flags([BASE]), ["-x"])
        with self.assertRaises(hf.HotfixError):
            hf.pick_flags([])

    def test_classify(self):
        self.assertEqual(hf.classify_pick(0, False, False, False), "picked")
        self.assertEqual(hf.classify_pick(1, True, True, True), "conflict")
        self.assertEqual(hf.classify_pick(1, False, False, True), "empty")
        self.assertEqual(hf.classify_pick(1, False, True, True), "error")
        self.assertEqual(hf.classify_pick(1, False, False, False), "error")   # git refused to start: never "already in release"

    def test_the_first_failing_pick_stops_the_run(self):
        run = fake({f"git rev-list --parents -n 1 {FIX}": f"{FIX} {BASE}\n", f"git cherry-pick -x {FIX}": (1, ""),
                    "git diff --name-only": "a.py\n"})
        self.assertEqual(hf.run_picks([(985, FIX), (993, HEAD)], run),
                         {"result": "conflict", "picked": [], "skipped": [], "failed": 985, "files": ["a.py"]})
        self.assertFalse([c for c in run.calls if HEAD in c])   # the second PR is never touched
        self.assertIn(["git", "cherry-pick", "--abort"], run.calls)

    def test_an_unreadable_commit_names_its_pr(self):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            result = hf.run_picks([(985, FIX)], fake({}))
        self.assertEqual((result["result"], result["failed"]), ("error", 985))
        self.assertIn("PR #985", err.getvalue())

    def test_bad_pick_arguments_are_refused(self):
        for bad in (FIX, "x:" + FIX, "985:abc", "985:" + FIX + " ", ":" + FIX):
            with self.subTest(bad), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                hf.main(["pick", bad], runner=fake({}))


class Repo:
    """A real origin with main and a release, and a clone of it (so origin/* refs exist). No user git config."""

    def __init__(self, case):
        self.root = tempfile.mkdtemp()
        case.addCleanup(shutil.rmtree, self.root)
        self.env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t",
                    "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
        self.src = os.path.join(self.root, "src")
        self.work = os.path.join(self.root, "work")
        os.mkdir(self.src)
        self.git("init", "-q", "-b", "main")
        self.commit("app.txt", "one\n")
        self.git("branch", "release")
        self.git("branch", "releases/2026-12-21")
        self.prs = {}

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.src, env=self.env, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, path, text):
        with open(os.path.join(self.src, path), "w", encoding="utf-8") as f:
            f.write(text)
        self.git("add", path)
        self.git("commit", "-q", "-m", f"change {path}")
        return self.git("rev-parse", "HEAD")

    def merge(self, number, files):
        """One PR: a branch from main with one commit per file, merged with a merge commit."""
        self.git("switch", "-q", "-c", f"pr-{number}")
        for path, text in files.items():
            head = self.commit(path, text)
        self.git("switch", "-q", "main")
        self.git("merge", "-q", "--no-ff", "-m", f"Merge pull request #{number}", f"pr-{number}")
        self.prs[number] = pr(number=number, merge_commit_sha=self.git("rev-parse", "HEAD"), head={"sha": head}, commits=len(files))

    def clone(self):
        self.git("clone", "-q", self.src, self.work, cwd=self.root)

    def runner(self, argv):
        p = subprocess.run(argv, cwd=self.work, env=self.env, capture_output=True, text=True, check=False)
        return p.returncode, p.stdout

    def plan(self, *numbers):
        args = ["plan"]
        for n in numbers:
            path = os.path.join(self.root, f"pr-{n}.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self.prs[n], f)
            args += ["--pr-file", path]
        out = io.StringIO()
        with contextlib.redirect_stderr(io.StringIO()) as err:
            rc = hf.main(args, runner=self.runner, out=out)
        return rc, json.loads(out.getvalue()) if out.getvalue() else None, err.getvalue()

    def start(self, plan):
        self.git("switch", "-q", "-c", plan["hotfix"], plan["tip"], cwd=self.work)

    def pick(self, plan, start=True):
        if start:
            self.start(plan)
        out = io.StringIO()
        rc = hf.main(["pick", *plan["picks"].split()], runner=self.runner, out=out)
        return rc, json.loads(out.getvalue())

    def show(self, path):
        return self.git("show", f"HEAD:{path}", cwd=self.work)


def dependent(case):
    """PR 985 adds lib.txt; PR 993 changes it (so it cannot be picked without 985)."""
    r = Repo(case)
    r.merge(985, {"lib.txt": "helper\n"})
    r.merge(993, {"lib.txt": "helper\nuses helper\n", "test.txt": "test\n"})
    r.clone()
    return r


class TwoDependentPrs(unittest.TestCase):
    """AC1: plan + pick of two dependent commits."""

    def test_both_are_picked_in_order_onto_one_branch(self):
        r = dependent(self)
        rc, plan, _ = r.plan(985, 993)
        self.assertEqual(rc, 0)
        self.assertEqual((plan["hotfix"], plan["branch"], plan["already"], plan["skipped"], plan["prs"]),
                         ("hotfix/985-993", "releases/2026-12-21", False, "", "985 993"))
        rc, result = r.pick(plan)
        self.assertEqual((rc, result["result"], result["picked"]), (0, "picked", [985, 993]))
        self.assertEqual(r.show("lib.txt"), "helper\nuses helper")
        self.assertEqual(r.show("test.txt"), "test")
        self.assertEqual(r.git("rev-list", "--count", f"{plan['tip']}..HEAD", cwd=r.work), "2")
        self.assertIn("cherry picked from commit", r.git("log", "-1", "--format=%B", cwd=r.work))

    def test_a_pr_already_in_the_release_is_skipped(self):
        r = dependent(self)
        first = r.prs[985]["merge_commit_sha"]
        for branch in ("release", "releases/2026-12-21"):
            r.git("branch", "-f", branch, first)
        r.git("fetch", "-q", "origin", cwd=r.work)
        _, plan, _ = r.plan(985, 993)
        self.assertEqual((plan["skipped"], plan["picks"].split(":")[0], plan["already"]), ("985", "993", False))
        self.assertEqual(plan["hotfix"], "hotfix/985-993")
        self.assertEqual(r.pick(plan)[1]["picked"], [993])

    def test_all_in_the_release_is_already(self):
        r = dependent(self)
        for branch in ("release", "releases/2026-12-21"):
            r.git("branch", "-f", branch, "main")
        r.git("fetch", "-q", "origin", cwd=r.work)
        _, plan, _ = r.plan(985, 993)
        self.assertEqual((plan["already"], plan["picks"]), (True, ""))

    def test_a_change_picked_earlier_is_an_empty_pick_and_the_next_still_applies(self):
        r = dependent(self)
        r.git("switch", "-q", "releases/2026-12-21")
        r.git("cherry-pick", "-m", "1", r.prs[985]["merge_commit_sha"])
        r.git("branch", "-f", "release", "releases/2026-12-21")
        r.git("switch", "-q", "main")
        r.git("fetch", "-q", "origin", cwd=r.work)
        _, plan, _ = r.plan(985, 993)
        rc, result = r.pick(plan)
        self.assertEqual((rc, result["skipped"], result["picked"]), (0, [985], [993]))
        self.assertEqual(r.git("rev-list", "--count", f"{plan['tip']}..HEAD", cwd=r.work), "1")


class FailsClosed(unittest.TestCase):
    """AC2: an unmerged PR or a pick that does not apply stops the run."""

    def test_an_unmerged_pr_stops_the_plan_and_is_named(self):
        r = dependent(self)
        r.prs[993]["merged"] = False
        rc, plan, err = r.plan(985, 993)
        self.assertEqual((rc, plan), (1, None))
        self.assertIn("PR #993 is not merged", err)

    def test_the_wrong_order_conflicts_and_names_the_pr(self):
        r = dependent(self)
        _, plan, _ = r.plan(993, 985)
        rc, result = r.pick(plan)
        self.assertEqual((rc, result["result"], result["failed"], result["picked"]), (1, "conflict", 993, []))
        self.assertEqual(result["files"], ["lib.txt"])

    def test_a_later_conflict_fails_the_whole_run_and_leaves_a_clean_tree(self):
        r = Repo(self)
        r.merge(985, {"lib.txt": "helper\n"})
        r.merge(900, {"app.txt": "two\n"})      # not part of the hotfix
        r.merge(993, {"app.txt": "three\n"})
        r.clone()
        _, plan, _ = r.plan(985, 993)
        rc, result = r.pick(plan)
        self.assertEqual((rc, result["result"], result["failed"], result["picked"]), (1, "conflict", 993, [985]))
        self.assertEqual(r.git("status", "--porcelain", cwd=r.work), "")

    def test_a_pick_git_refuses_to_start_is_an_error_not_already_in_release(self):
        r = dependent(self)
        _, plan, _ = r.plan(985)
        r.start(plan)
        with open(os.path.join(r.work, "lib.txt"), "w", encoding="utf-8") as f:
            f.write("untracked\n")   # as git does for any pick it will not start: rc != 0, nothing staged, nothing unmerged
        rc, result = r.pick(plan, start=False)
        self.assertEqual((rc, result["result"], result["failed"]), (1, "error", 985))


if __name__ == "__main__":
    unittest.main()
