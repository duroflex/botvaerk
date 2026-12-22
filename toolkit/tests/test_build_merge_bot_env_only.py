import json
import os
import re
import tempfile
import unittest

from botvaerk_checks import runner
from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_merge_bot_env_only import MergeBotEnvOnly
from botvaerk_checks.config import Config, Profile
from botvaerk_checks.context.fixture import FixtureContext
from botvaerk_merge_bot import PROTECTED_PREFIXES

W = ".github/workflows/"
BOT = W + "bot.yml"
NEW = W + "new.yml"
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")


def read(path):
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        return f.read()


def wf(env="", extra="", jobs=""):
    return f"name: x\non: push\n{extra}jobs:\n  a:\n    runs-on: x\n{env}    steps:\n      - run: echo hi\n{jobs}"


def allow(path=BOT, *jobs):
    return {"file": path, "jobs": list(jobs or ("a",))}


def run(head, base=None, params=None, path=NEW, changes=None):
    params = {"allowed_files": [allow()]} if params is None else params
    ctx = FixtureContext({"changed_files": [path], "files": {path: head} if head is not None else {},
                          "pr_file_changes": changes or []})
    with tempfile.TemporaryDirectory() as d:
        if base is not None:
            os.makedirs(os.path.join(d, W))
            with open(os.path.join(d, path), "w", encoding="utf-8") as f:
                f.write(base)
        view = runner.TrustedView(ctx, Config({"params": {"build.merge-bot-env-only": params}}), Profile(""), trusted_dir=d)
        return MergeBotEnvOnly().run(view)


class MergeBotEnvOnlyTest(unittest.TestCase):
    def assertFails(self, *texts, **kw):
        for text in texts:
            with self.subTest(text=text):
                r = run(text, **kw)
                self.assertEqual(r.status, Status.FAIL, r.findings)

    def assertPasses(self, *texts, **kw):
        for text in texts:
            with self.subTest(text=text):
                r = run(text, **kw)
                self.assertEqual(r.status, Status.PASS, r.findings)

    def test_allowed_file_passes(self):
        self.assertPasses(wf("    environment: merge-bot\n"), path=BOT)

    def test_disallowed_file_fails(self):
        r = run(wf("    environment: merge-bot\n"))
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn(f"{NEW} job a: environment is merge-bot", r.findings[0])
        self.assertFails(wf("    environment: ' Merge-Bot '\n"), wf('    "environment": "merge-bot"  # x\n'),
                         wf("    Environment: MERGE-BOT\n"), wf("    environment: >-\n      merge-bot\n"),
                         "\ufeff" + wf("    environment: merge-bot\n"))

    def test_mapping_form_fails(self):
        self.assertFails(wf("    environment:\n      name: merge-bot\n      url: x\n"),
                         wf("    environment:\n      url: x\n      Name: merge-bot\n"),
                         wf("    environment: {name: merge-bot}\n"), wf("    environment:\n      url: x\n"),
                         wf("    environment:\n      - merge-bot\n"))

    def test_expression_fails(self):
        self.assertFails(wf("    environment: ${{ vars.E }}\n"), wf("    environment:\n      name: ${{ inputs.e }}\n"),
                         wf("    environment:\n"))

    def test_push_environment(self):
        call = "on: push\njobs:\n  a:\n    uses: ./.github/workflows/reusable-next-bot.yml\n    with:\n      push_environment: {}\n"
        self.assertFails(call.format("merge-bot"), call.format("${{ vars.E }}"), call.format("x").replace(
            "with:\n      push_environment: x", "with: {push_environment: merge-bot}"))
        self.assertPasses(call.format("staging"), call.format("''"))

    def test_other_environments_pass(self):
        self.assertPasses(wf(), wf("    environment: production\n"), wf("    environment:\n      name: staging\n"),
                          wf("    # environment: merge-bot\n"))

    def test_malformed_and_unreadable_fail_closed(self):
        env = "    environment: merge-bot\n"
        self.assertFails(
            "jobs: [\n", "not yaml at all\n", "on: push\n", "jobs: {a: {environment: merge-bot}}\n",
            "jobs:\n  a: {environment: merge-bot}\n", "x: &e merge-bot\njobs:\n  a:\n    environment: *e\n",
            wf() + "---\n" + wf(env), wf("    environment: a\n    environment: merge-bot\n"),
            # a quote or bracket left open, to make the reader and YAML disagree about where a job starts
            wf("    if: 'x''\n  z: |\n      '\n" + env), wf("    if: [a,\n  z: |\n      ]\n" + env),
            wf("    if: ['a'',\n  z: |\n      ']\n" + env),
            wf(extra="x:\n  - - 'a\n  y: |\n    '\n"))
        r = run(None)
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("cannot be read", r.findings[0])

    def test_unchanged_job_is_not_judged(self):
        base = wf("    environment: ${{ inputs.e }}\n")
        other = "  b:\n    runs-on: x\n"
        self.assertPasses(base, base + other, "# top\n" + base, base=base)
        self.assertFails(base + "  b:\n    runs-on: x\n    environment: merge-bot\n",
                         base.replace("echo hi", "echo ${{ secrets.K }}"),
                         base.replace("jobs:", "env:\n  BASH_ENV: x\njobs:"), base=base)
        self.assertFails(base, base="not yaml\n")

    def test_indentation_change_inside_a_script_counts(self):
        base = wf("    environment: merge-bot\n").replace("run: echo hi", "run: |\n          if x:\n            y()\n          z()")
        self.assertPasses(base, base=base)
        self.assertFails(base.replace("          z()", "            z()"), base=base)

    def test_unchanged_workflows_and_removed_files(self):
        r = run("x", path="src/a.py")
        self.assertEqual(r.status, Status.SKIP)
        r = run(None, changes=[{"filename": NEW, "status": "removed"}])
        self.assertEqual(r.status, Status.SKIP)

    def test_only_the_listed_job_of_an_allowed_file(self):
        env = "    environment: merge-bot\n"
        self.assertPasses(wf(env), path=BOT)
        other = wf(env, jobs="  b:\n    runs-on: x\n" + env)
        r = run(other, base=wf(env), path=BOT)
        self.assertEqual((r.status, len(r.findings)), (Status.FAIL, 1), r.findings)
        self.assertIn(f"{BOT} job b: environment is merge-bot", r.findings[0])
        self.assertFails(wf(jobs="  b:\n    uses: ./.github/workflows/r.yml\n    with:\n      push_environment: merge-bot\n"),
                         path=BOT)
        self.assertPasses(wf(env, jobs="  b:\n    runs-on: x\n"), path=BOT)
        self.assertFails(wf(env), path=NEW)

    def test_job_level_uses(self):
        call = "on: push\njobs:\n  a:\n    uses: {}\n"
        sha = "a" * 40
        pinned = f"o/r/.github/workflows/x.yml@{sha}"
        bad = (f"duroflex/botvaerk/.github/workflows/evil.yml@{sha}", "attacker/repo/.github/workflows/x.yml@main",
               "./.github/workflows/../x.yml", "./elsewhere/x.yml", f"./.github/workflows/x.yml@{sha}", "[x]")
        self.assertFails(*(call.format(u) for u in bad))
        self.assertFails(*(call.format(u) for u in bad), path=BOT)   # an allowed job too
        self.assertFails(wf(jobs="  b:\n    Uses: o/r/.github/workflows/x.yml@main\n"), base=wf())
        self.assertPasses(call.format("./.github/workflows/x.yml"), call.format("'./.github/workflows/x.yaml'"))
        params = {"allowed_files": [], "allowed_reusables": [pinned]}
        self.assertPasses(call.format(pinned), params=params)
        self.assertFails(call.format(pinned[:-1] + "b"), call.format(pinned.replace("x.yml", "y.yml")), params=params)
        self.assertPasses(call.format(bad[1]), base=call.format(bad[1]))   # unchanged jobs are not judged

    def test_allowed_reusables_must_be_pinned(self):
        for value in ("o/r/x.yml@" + "a" * 40, ["o/r/.github/workflows/x.yml@main"], [1]):
            with self.subTest(value=value):
                r = run(wf(), params={"allowed_files": [], "allowed_reusables": value})
                self.assertEqual(r.status, Status.FAIL)
                self.assertIn("allowed_reusables must be", r.findings[0])

    def test_a_rewritten_path_that_is_also_a_rename_source_is_judged(self):
        changes = [{"filename": W + "b.yml", "status": "renamed", "previous_filename": NEW},
                   {"filename": NEW, "status": "added"}]
        r = run(wf("    environment: merge-bot\n"), changes=changes)
        self.assertEqual(r.status, Status.FAIL, r.findings)

    def test_params(self):
        env = wf("    environment: merge-bot\n")
        self.assertEqual(run(env, params={}).status, Status.SKIP)
        self.assertEqual(run(env, params={"allowed_files": []}, path=BOT).status, Status.FAIL)
        for bad in (BOT, [BOT], [{"file": BOT}], [{"file": BOT, "jobs": "a"}], [dict(allow(), extra=1)]):
            with self.subTest(bad=bad):
                r = run(env, params={"allowed_files": bad}, path=BOT)
                self.assertEqual(r.status, Status.FAIL)
                self.assertIn("allowed_files must be", r.findings[0])
        self.assertEqual(run(env, params={"allowed_files": [], "environment": ""}).status, Status.FAIL)
        prod = {"allowed_files": [], "environment": "prod"}
        self.assertEqual(run(env, params=prod).status, Status.PASS)
        self.assertEqual(run(wf("    environment: Prod\n"), params=prod).status, Status.FAIL)


class MergeBotEnvOnlyWiringTest(unittest.TestCase):
    """Botvaerk's own config and workflows."""

    def setUp(self):
        self.params = json.loads(read(".botvaerk/config.json"))["params"]["build.merge-bot-env-only"]
        self.files = sorted(W + n for n in os.listdir(os.path.join(ROOT, W)) if n.endswith((".yml", ".yaml")))

    def judge_all(self, extra=None):
        """Every workflow of this repo judged as new (no base copy)."""
        files = {p: read(p) for p in self.files}
        files.update(extra or {})
        ctx = FixtureContext({"changed_files": sorted(files), "files": files, "pr_file_changes": []})
        view = runner.TrustedView(ctx, Config({"params": {"build.merge-bot-env-only": self.params}}), Profile(""))
        return MergeBotEnvOnly().run(view)

    def test_this_repo_passes(self):
        r = self.judge_all()
        self.assertEqual(r.status, Status.PASS, r.findings)

    def test_another_workflow_using_the_environment_fails(self):
        r = self.judge_all({NEW: wf("    environment: merge-bot\n")})
        self.assertEqual(r.status, Status.FAIL)
        self.assertEqual(len(r.findings), 1, r.findings)
        self.assertIn(f"{NEW} job a: environment is merge-bot", r.findings[0])

    def test_allowed_files_exist_and_are_protected(self):
        allowed = self.params["allowed_files"]
        self.assertEqual(allowed, [allow(W + "merge-bot.yml", "queue", "watch"), allow(W + "reusable-next-bot.yml", "next")])
        for path in [a["file"] for a in allowed]:
            self.assertIn(path, self.files)
            self.assertTrue(path.startswith(PROTECTED_PREFIXES), path)

    def test_job_compares_the_live_head_on_both_events(self):
        job = re.search(r"(?ms)^  merge-bot-env-only:\n.*?(?=^  # |\Z)", read(W + "pr-checks.yml")).group(0)
        step = job.split("- name: Read the PR\n")[1].split("- name: ")[0]
        self.assertNotIn("\n        if:", step)
        self.assertIn("RUN_SHA: ${{ github.event.pull_request.head.sha || github.sha }}", step)
        self.assertIn("PR: ${{ github.event.pull_request.number || inputs.pr }}", step)
        self.assertRegex(step, r'if \[ "\$head" != "\$RUN_SHA" \]; then\n.*\n +fi')
        self.assertIn("exit 1", step.split('"$head" != "$RUN_SHA"')[1].split("fi\n")[0])

    def test_job_runs_the_base_engine_and_fails_closed(self):
        job = re.search(r"(?ms)^  merge-bot-env-only:\n.*?(?=^  # |\Z)", read(W + "pr-checks.yml")).group(0)
        self.assertIn("name: merge-bot-env-only", job)
        self.assertIn("ref: ${{ github.event.pull_request.base.sha || steps.pr.outputs.base }}", job)
        self.assertEqual(job.count("actions/checkout@"), 1)
        self.assertIn("working-directory: trusted-base/toolkit", job)
        self.assertIn('--trusted-root "$GITHUB_WORKSPACE/trusted-base" --only build.merge-bot-env-only', job)
        self.assertIn("the guard fails closed\"; exit 1", job)
        self.assertNotIn("PYTHONPATH", job)


if __name__ == "__main__":
    unittest.main()
