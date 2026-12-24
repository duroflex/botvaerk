"""Tests of botvaerk_release/cut.py on a real temp repo with a real bare origin (the check runs are faked), and of the shape of
reusable-release-cut.yml and its caller release-cut.yml (#459); the workflow's run scripts are run with bash and a fake `gh`."""
import datetime
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from botvaerk_forge import ForgeError
from botvaerk_forge.fake import FakeForge
from botvaerk_release import cut, hotfix

try:
    import yaml
except ImportError:  # pragma: no cover  (test_workflows_valid_yaml fails CI when it is missing)
    yaml = None

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
DAY = datetime.date(2026, 1, 5)


def check(name, conclusion="success", status="completed", started="2026-01-05T10:00:00Z", ident=1, app="github-actions"):
    return {"name": name, "status": status, "conclusion": conclusion, "started_at": started, "id": ident, "app": {"slug": app}}


GREEN = [check("tests"), check("scan")]


class Repo:
    """A bare origin with main, and a clone of it."""

    def __init__(self, test):
        tmp = tempfile.TemporaryDirectory()
        test.addCleanup(tmp.cleanup)
        self.origin = os.path.join(tmp.name, "origin.git")
        self.work = os.path.join(tmp.name, "work")
        self.env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t",
                    "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
        self.git("init", "-q", "--bare", "-b", "main", self.origin, cwd=tmp.name)
        self.git("clone", "-q", self.origin, self.work, cwd=tmp.name)
        self.runs = list(GREEN)

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.work, env=self.env, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, message="c", push="main"):
        self.git("commit", "-q", "--allow-empty", "-m", message)
        self.git("push", "-q", "origin", f"HEAD:refs/heads/{push}")
        return self.git("rev-parse", "HEAD")

    def write(self, name, text, message=None, push="main"):
        with open(os.path.join(self.work, name), "w", encoding="utf-8") as f:
            f.write(text)
        self.git("add", name)
        return self.commit(message or name, push=push)

    def hotfix(self, sha):
        """What the Hotfix workflow does: its own pick onto the release tip, then a fast-forward of release."""
        self.git("fetch", "-q", "origin")
        self.git("switch", "-q", "--detach", "origin/release")
        result = hotfix.run_pick(sha, lambda argv: self.runner(argv)[:2])
        assert result["result"] == "picked", result
        self.git("push", "-q", "origin", "HEAD:refs/heads/release")
        tip = self.git("rev-parse", "HEAD")
        self.git("switch", "-q", "main")
        return tip

    def refs(self):
        out = self.git("for-each-ref", "--format=%(refname:lstrip=2) %(objectname)", "refs/heads/", cwd=self.origin)
        return dict(line.split() for line in out.splitlines())

    def runner(self, argv):
        p = subprocess.run(argv, cwd=self.work, env=self.env, capture_output=True, text=True, check=False)
        return p.returncode, p.stdout, p.stderr

    def cut(self, sha, *extra, checks="tests, scan", fetch=True):
        if fetch:
            self.git("fetch", "-q", "--prune", "origin")
        out = io.StringIO()
        ticks = iter(range(0, 10**6, 60))
        rc = cut.main(["--repo", "o/r", "--cut-sha", sha, "--date", DAY.isoformat(), "--required-checks", checks, "--wait-minutes", "2",
                       *extra], runner=self.runner, out=out, sleep=lambda s: None, clock=lambda: next(ticks),
                       forge=FakeForge(commit_checks={sha: self.runs}))
        return rc, out.getvalue()


class Cut(unittest.TestCase):
    def setUp(self):
        self.repo = Repo(self)
        self.sha = self.repo.commit("one")

    def test_the_first_cut_creates_release_and_the_dated_branch(self):
        rc, out = self.repo.cut(self.sha)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.repo.refs(), {"main": self.sha, "release": self.sha, "releases/2026-01-05": self.sha})

    def test_later_cuts_fast_forward_and_never_reuse_a_branch(self):
        self.repo.cut(self.sha)
        second = self.repo.commit("two")
        self.assertEqual(self.repo.cut(second)[0], 0)
        third = self.repo.commit("three")
        self.assertEqual(self.repo.cut(third)[0], 0)
        self.assertEqual(self.repo.refs(), {"main": third, "release": third, "releases/2026-01-05": self.sha,
                                            "releases/2026-01-05-2": second, "releases/2026-01-05-3": third})

    def test_the_commit_of_the_run_is_cut_even_when_main_moved_on(self):
        self.repo.commit("two")
        self.assertEqual(self.repo.cut(self.sha)[0], 0)
        self.assertEqual(self.repo.refs()["release"], self.sha)

    def test_a_dry_run_changes_nothing(self):
        out_file = os.path.join(self.repo.work, "output")
        rc, out = self.repo.cut(self.sha, "--dry-run", "--output", out_file)
        self.assertEqual(rc, 0, out)
        self.assertIn("Would create `releases/2026-01-05`", out)
        self.assertEqual(self.repo.refs(), {"main": self.sha})
        with open(out_file, encoding="utf-8") as f:
            self.assertEqual(f.read(), "action=cut\n")

    def test_nothing_new_is_a_green_no_op_and_an_older_commit_too(self):
        second = self.repo.commit("two")
        self.repo.cut(second)
        before = self.repo.refs()
        for sha in (second, self.sha):
            rc, out = self.repo.cut(sha)
            self.assertEqual(rc, 0, out)
            self.assertIn("Nothing new", out)
        self.assertEqual(self.repo.refs(), before)

    def test_a_release_that_moved_after_the_fetch_refuses_the_whole_push(self):
        self.repo.cut(self.sha)
        second = self.repo.commit("two")
        self.repo.git("fetch", "-q", "origin")
        self.repo.git("switch", "-q", "-c", "other", self.sha)
        other = self.repo.commit("moved meanwhile", push="release")
        self.repo.git("update-ref", "refs/remotes/origin/release", self.sha)   # the clone still sees the old pointer
        rc, out = self.repo.cut(second, fetch=False)
        self.assertEqual(rc, 1)
        self.assertIn("push was refused", out)
        self.assertEqual(self.repo.refs()["release"], other)
        self.assertNotIn("releases/2026-01-05-2", self.repo.refs())   # atomic: neither ref moved

    def test_a_commit_that_is_not_on_main_is_refused(self):
        self.repo.git("switch", "-q", "-c", "side")
        side = self.repo.commit("side", push="side")
        rc, out = self.repo.cut(side)
        self.assertEqual(rc, 1)
        self.assertIn("not a commit on main", out)

    def test_red_unfinished_or_missing_checks_push_nothing(self):
        for runs, word in (([check("tests"), check("scan", "failure")], "not green"),
                           ([check("tests")], "never ran"),
                           ([check("tests"), check("scan", None, "in_progress")], "never ran"),
                           ([check("tests"), check("scan", app="some-other-app")], "never ran"),
                           ([check("tests"), check("scan", "skipped")], "not green")):
            self.repo.runs = runs
            rc, out = self.repo.cut(self.sha)
            self.assertEqual(rc, 1, out)
            self.assertIn(word, out)
            self.assertIn("scan", out)
            self.assertEqual(self.repo.refs(), {"main": self.sha})

    def test_no_required_check_is_refused(self):
        rc, out = self.repo.cut(self.sha, checks=" , ")
        self.assertEqual(rc, 1)
        self.assertIn("never cut unchecked", out)


class AfterAHotfix(unittest.TestCase):
    def setUp(self):
        self.repo = Repo(self)
        self.first = self.repo.write("app", "one\n")
        self.assertEqual(self.repo.cut(self.first)[0], 0)

    def assert_result(self, out, release_before, sha, branch):
        refs = self.repo.refs()
        new = refs["release"]
        self.assertEqual(refs[branch], new)
        self.repo.git("fetch", "-q", "origin")
        self.assertEqual(self.repo.git("rev-parse", f"{new}^1", f"{new}^2").split(), [release_before, sha])
        self.assertEqual(self.repo.git("rev-parse", f"{new}^{{tree}}"), self.repo.git("rev-parse", f"{sha}^{{tree}}"))
        self.assertIn(new, out)
        return new

    def test_the_cut_releases_mains_tree_on_top_of_the_hotfix_and_so_do_later_cuts(self):
        fix = self.repo.write("app", "fixed\n")
        picked = self.repo.hotfix(fix)
        second = self.repo.write("app", "changed again\n")
        rc, out = self.repo.cut(second)
        self.assertEqual(rc, 0, out)
        one = self.assert_result(out, picked, second, "releases/2026-01-05-2")
        rc, out = self.repo.cut(second)
        self.assertIn("Nothing new", out)
        third = self.repo.write("other", "x\n")   # a cut on top of a result commit, no hotfix in between
        rc, out = self.repo.cut(third)
        self.assertEqual(rc, 0, out)
        two = self.assert_result(out, one, third, "releases/2026-01-05-3")
        picked = self.repo.hotfix(self.repo.write("app", "second fix\n"))
        self.assertEqual(self.repo.git("rev-parse", f"{picked}^"), two)
        fourth = self.repo.write("other", "y\n")
        rc, out = self.repo.cut(fourth)
        self.assertEqual(rc, 0, out)
        self.assert_result(out, picked, fourth, "releases/2026-01-05-4")

    def test_a_hotfix_of_a_merge_commit_counts(self):
        self.repo.git("switch", "-q", "-c", "topic")
        self.repo.write("feature", "f\n", push="topic")
        self.repo.git("switch", "-q", "main")
        self.repo.git("merge", "-q", "--no-ff", "--no-edit", "topic")
        self.repo.git("push", "-q", "origin", "main")
        picked = self.repo.hotfix(self.repo.git("rev-parse", "HEAD"))
        second = self.repo.write("app", "two\n")
        rc, out = self.repo.cut(second)
        self.assertEqual(rc, 0, out)
        self.assert_result(out, picked, second, "releases/2026-01-05-2")

    def test_a_dry_run_writes_nothing(self):
        self.repo.hotfix(self.repo.write("app", "fixed\n"))
        second = self.repo.write("other", "x\n")
        self.repo.git("fetch", "-q", "origin")
        before = self.repo.refs(), self.repo.git("count-objects", "-v")
        rc, out = self.repo.cut(second, "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("a new commit", out)
        self.assertEqual((self.repo.refs(), self.repo.git("count-objects", "-v")), before)

    def assert_refused(self, sha, lost):
        before = self.repo.refs()
        for extra in ((), ("--dry-run",)):
            rc, out = self.repo.cut(sha, *extra)
            self.assertEqual(rc, 1, out)
            self.assertIn("would be lost", out)
            self.assertIn(lost, out)
            self.assertEqual(self.repo.refs(), before)

    def release_only(self, message):
        self.repo.git("fetch", "-q", "origin")
        self.repo.git("switch", "-q", "--detach", "origin/release")
        sha = self.repo.write("only", "release\n", message, push="release")
        self.repo.git("switch", "-q", "main")
        return sha

    def test_a_release_only_commit_without_a_trailer_is_refused(self):
        lost = self.release_only("by hand")
        self.assert_refused(self.repo.write("app", "two\n"), lost)

    def test_a_trailer_naming_a_commit_that_is_not_on_main_is_refused(self):
        self.repo.git("switch", "-q", "-c", "side")
        side = self.repo.write("side", "s\n", push="side")
        self.repo.git("switch", "-q", "main")
        lost = self.release_only(f"x\n\n(cherry picked from commit {side})")
        self.assert_refused(self.repo.write("app", "two\n"), lost)

    def test_a_trailer_naming_an_unknown_commit_is_refused(self):
        lost = self.release_only(f"x\n\n(cherry picked from commit {'0' * 40})")
        self.assert_refused(self.repo.write("app", "two\n"), lost)

    def test_a_fix_that_the_cut_commit_does_not_hold_yet_is_refused(self):
        older = self.repo.write("app", "two\n")
        picked = self.repo.hotfix(self.repo.write("other", "fix\n"))
        self.assert_refused(older, picked)

    def test_a_release_only_commit_after_an_earlier_result_is_refused(self):
        self.repo.hotfix(self.repo.write("app", "fixed\n"))
        self.assertEqual(self.repo.cut(self.repo.write("other", "x\n"))[0], 0)
        lost = self.release_only("by hand")
        self.assert_refused(self.repo.write("other", "y\n"), lost)

    def test_a_hand_made_merge_of_main_into_release_on_top_of_a_hand_made_commit_is_refused(self):
        lost = self.release_only("by hand")
        second = self.repo.write("app", "two\n")
        self.repo.git("switch", "-q", "--detach", lost)
        self.repo.git("merge", "-q", "--no-ff", "--no-edit", second)
        self.repo.git("push", "-q", "origin", "HEAD:refs/heads/release")
        merge = self.repo.git("rev-parse", "HEAD")
        self.repo.git("switch", "-q", "main")
        third = self.repo.write("other", "x\n")
        self.assert_refused(third, lost)
        self.assert_refused(third, merge)


class Rules(unittest.TestCase):
    def test_the_newest_run_of_a_name_counts(self):
        old = check("tests", "failure", started="2026-01-05T09:00:00Z", ident=9)
        self.assertEqual(cut.check_state([old, check("tests", ident=2)], ["tests"]), ([], []))
        newer = check("tests", "failure", started="2026-01-05T11:00:00Z", ident=3)
        self.assertEqual(cut.check_state([newer, check("tests", ident=2)], ["tests"]), (["tests"], []))

    def test_waits_until_a_running_check_finishes(self):
        answers = [[check("tests", None, "queued")], [check("tests")]]
        slept = []
        forge = FakeForge()
        forge.commit_check_runs = lambda sha: answers.pop(0)
        cut.require_green(forge, "a" * 40, ["tests"], 5, sleep=slept.append, clock=lambda: 0)
        self.assertEqual(slept, [cut.INTERVAL])

    def test_an_unreadable_forge_stops_the_cut(self):
        def refuse(sha):
            raise ForgeError(403, "no", "GET x")
        forge = FakeForge()
        forge.commit_check_runs = refuse
        with self.assertRaisesRegex(cut.CutError, "cannot read the check runs"):
            cut.require_green(forge, "a" * 40, ["tests"], 5)

    def test_runs_by_file_path_in_isolated_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = subprocess.run([sys.executable, "-I", cut.__file__, "--help"], cwd=tmp, capture_output=True, text=True, check=False)
        self.assertEqual(p.returncode, 0, p.stderr)


def load(name):
    with open(os.path.join(ROOT, ".github", "workflows", name), encoding="utf-8") as f:
        text = f.read()
    return text, yaml.safe_load(text)


@unittest.skipIf(yaml is None, "PyYAML not installed")
class Shape(unittest.TestCase):
    def test_the_caller_is_a_button_with_a_dry_run(self):
        _, wf = load("release-cut.yml")
        triggers = wf.get("on", wf.get(True))
        self.assertEqual(list(triggers), ["workflow_dispatch"])
        self.assertEqual(list(triggers["workflow_dispatch"]["inputs"]), ["dry_run"])
        job = wf["jobs"]["cut"]
        self.assertEqual(job["uses"], "./.github/workflows/reusable-release-cut.yml")
        self.assertEqual(job["permissions"], {"contents": "write", "checks": "read"})
        self.assertEqual(job["with"]["required_checks"].split("\n")[:2], ["repo checks", "gitleaks"])

    def test_only_the_cut_job_can_write_and_it_is_skipped_on_a_dry_run(self):
        _, wf = load("reusable-release-cut.yml")
        self.assertEqual(wf["permissions"], {})
        self.assertEqual(wf["jobs"]["plan"]["permissions"], {"contents": "read", "checks": "read"})
        self.assertEqual(wf["jobs"]["cut"]["permissions"], {"contents": "write", "checks": "read"})
        self.assertEqual(wf["jobs"]["cut"]["if"], "needs.plan.outputs.action == 'cut' && !inputs.dry_run")

    def test_the_only_action_is_checkout_so_a_strict_actions_policy_lets_the_run_start(self):
        _, wf = load("reusable-release-cut.yml")
        used = {s["uses"].split("@")[0] for job in wf["jobs"].values() for s in job["steps"] if "uses" in s}
        self.assertEqual(used, {"actions/checkout"})

    def test_a_stopped_cut_fails_its_step_although_the_output_is_piped(self):
        _, wf = load("reusable-release-cut.yml")
        piped = [s for job in wf["jobs"].values() for s in job["steps"] if "| tee" in s.get("run", "")]
        self.assertEqual([s.get("shell") for s in piped], ["bash", "bash"])

    def test_pins_main_only_no_expression_in_scripts_and_never_forced(self):
        text, wf = load("reusable-release-cut.yml")
        self.assertIn('"refs/heads/main"', wf["jobs"]["plan"]["steps"][0]["run"])
        for job in wf["jobs"].values():
            for s in job["steps"]:
                self.assertNotIn("${{", s.get("run", ""))
                if "uses" in s:
                    self.assertRegex(s["uses"], r"@[0-9a-f]{40}$")
                    if s["uses"].startswith("actions/checkout"):
                        self.assertIs(s["with"]["persist-credentials"], False)
        self.assertNotRegex(text, r"--force|force=true|push [^\n]*\+")


FAKE_GH = """#!/bin/sh
# answers the only read of cut.py: the check runs of a commit
echo "$*" >> "$GH_LOG"
cat "$CHECK_RUNS"
"""


@unittest.skipUnless(yaml is not None and shutil.which("bash"), "needs PyYAML and bash")
class Scripts(unittest.TestCase):
    """The three run steps of reusable-release-cut.yml, with the required checks of Botvaerk's own caller."""

    def setUp(self):
        self.repo = Repo(self)
        self.sha = self.repo.write("app", "one\n")
        self.top = os.path.dirname(self.repo.work)
        with open(self.path("gh"), "w", encoding="utf-8") as f:
            f.write(FAKE_GH)
        os.chmod(self.path("gh"), 0o755)
        self.required = load("release-cut.yml")[1]["jobs"]["cut"]["with"]["required_checks"]
        self.answer([check("repo checks"), check("gitleaks")])
        _, wf = load("reusable-release-cut.yml")
        self.guard, self.plan_step = [s for s in wf["jobs"]["plan"]["steps"] if "run" in s]
        [self.cut_step] = [s for s in wf["jobs"]["cut"]["steps"] if "run" in s]

    def path(self, name):
        return os.path.join(self.top, name)

    def read(self, name):
        if not os.path.exists(self.path(name)):
            return ""
        with open(self.path(name), encoding="utf-8") as f:
            return f.read()

    def answer(self, runs):
        with open(self.path("checks.json"), "w", encoding="utf-8") as f:
            json.dump({"check_runs": runs}, f)

    def bash(self, step, sha, **env):
        """Runs the step's script as Actions would, with the step's own literal env values."""
        self.repo.git("fetch", "-q", "origin")
        for package in ("botvaerk_release", "botvaerk_forge", "botvaerk_gate"):
            shutil.copytree(os.path.join(ROOT, "toolkit", package),
                            os.path.join(self.repo.work, ".botvaerk-toolkit", "toolkit", package), dirs_exist_ok=True)
        literal = {k: v for k, v in step.get("env", {}).items() if "${{" not in v}
        base = {**self.repo.env, **literal, "PATH": self.top + os.pathsep + os.environ["PATH"], "RUNNER_TEMP": self.path("runner"),
                "GITHUB_OUTPUT": self.path("output"), "GITHUB_STEP_SUMMARY": self.path("summary"), "GITHUB_REPOSITORY": "o/r",
                "GITHUB_SERVER_URL": "https://example.invalid", "GITHUB_SHA": sha, "GH_TOKEN": "x", "GH_LOG": self.path("gh.log"),
                "CHECK_RUNS": self.path("checks.json"), "REQUIRED": self.required, "WAIT": "0"}
        os.makedirs(self.path("runner"), exist_ok=True)
        flags = ["-eo", "pipefail"] if step.get("shell") == "bash" else ["-e"]   # as Actions runs it
        p = subprocess.run(["bash", *flags, "-c", step["run"]], cwd=self.repo.work, env={**base, **env}, capture_output=True,
                           text=True, check=False)
        return p.returncode, p.stdout + p.stderr

    def test_the_guard_step_wants_main_and_a_full_toolkit_sha(self):
        good = {"REF": "refs/heads/main", "TOOLKIT_REF": "a" * 40}
        self.assertEqual(self.bash(self.guard, self.sha, **good)[0], 0)
        for bad, word in (({"REF": "refs/heads/release"}, "runs on main only"), ({"TOOLKIT_REF": "main"}, "full 40-char"),
                          ({"TOOLKIT_REF": "a" * 39}, "full 40-char")):
            rc, out = self.bash(self.guard, self.sha, **{**good, **bad})
            self.assertEqual(rc, 1, out)
            self.assertIn(word, out)

    def test_the_plan_step_hands_date_and_action_to_the_cut_job_and_pushes_nothing(self):
        rc, out = self.bash(self.plan_step, self.sha)
        self.assertEqual(rc, 0, out)
        self.assertRegex(self.read("output"), r"\Adate=\d{4}-\d\d-\d\d\naction=cut\n\Z")
        self.assertIn("Dry run, nothing pushed", self.read("summary"))
        self.assertIn(f"commits/{self.sha}/check-runs", self.read("gh.log"))
        self.assertEqual(self.repo.refs(), {"main": self.sha})

    def test_the_plan_step_fails_when_a_required_check_is_red(self):
        self.answer([check("repo checks"), check("gitleaks", "failure")])
        rc, out = self.bash(self.plan_step, self.sha)
        self.assertEqual(rc, 1, out)
        self.assertIn("not green", self.read("summary"))
        self.assertNotIn("action=", self.read("output"))

    def test_the_cut_step_releases_after_a_hotfix_with_the_actions_bot_as_author_and_committer(self):
        rc, out = self.bash(self.cut_step, self.sha, DATE=DAY.isoformat())
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.repo.refs(), {"main": self.sha, "release": self.sha, "releases/2026-01-05": self.sha})
        self.repo.hotfix(self.repo.write("app", "fixed\n"))
        second = self.repo.write("other", "x\n")
        rc, out = self.bash(self.cut_step, second, DATE=DAY.isoformat())
        self.assertEqual(rc, 0, out)
        new = self.repo.refs()["release"]
        self.assertEqual(self.repo.refs()["releases/2026-01-05-2"], new)
        bot = "github-actions[bot] <41898282+github-actions[bot]@users.noreply.github.com>"
        self.repo.git("fetch", "-q", "origin")
        self.assertEqual(self.repo.git("log", "-1", "--format=%an <%ae>%n%cn <%ce>", new).splitlines(), [bot, bot])


if __name__ == "__main__":
    unittest.main()
