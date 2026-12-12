"""Wiring tests of the RC flow files (text checks, no YAML parser: the toolkit is standard library only).

They fail when a reusable workflow loses its pins, its least-privilege permissions or its trust rules, when a caller
drifts from the reusable workflow it calls, or when Botvaerk's own .botvaerk/config.json stops allowing the flow."""
import fnmatch
import json
import os
import re
import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_base_allowed import BaseAllowed
from botvaerk_checks.context.fixture import FixtureContext
from botvaerk_rc.rc_publish import parse_parts

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
WF = os.path.join(ROOT, ".github", "workflows")
REUSABLE = ("rc-build.yml", "rc-cut.yml", "rc-merge-gate.yml", "rc-sync-batches.yml")
CALLERS = ("botvaerk-cut-rc.yml", "botvaerk-merge-bot.yml", "botvaerk-merge-gate.yml", "botvaerk-post-merge.yml",
           "botvaerk-rc.yml", "botvaerk-sync-batches.yml")
USES = re.compile(r"^\s*(?:-\s*)?uses:\s*(\S+)(?:\s+#\s*(\S.*))?$")


def read(name):
    with open(os.path.join(WF, name), encoding="utf-8") as f:
        return f.read()


def run_blocks(text):
    """The script text of every `run:` step (a block scalar or a one-liner)."""
    lines, blocks, i = text.splitlines(), [], 0
    while i < len(lines):
        m = re.match(r"^(\s*)(?:-\s*)?run:\s*(.*)$", lines[i])
        if not m:
            i += 1
            continue
        indent, rest = len(m.group(1)), m.group(2)
        if rest and rest[0] not in "|>":
            blocks.append(rest)
            i += 1
            continue
        body, i = [], i + 1
        while i < len(lines) and (not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip()) > indent):
            body.append(lines[i])
            i += 1
        blocks.append("\n".join(body))
    return blocks


class ReusableWorkflowsTest(unittest.TestCase):
    def test_every_remote_action_is_pinned_by_sha_with_a_version_comment(self):
        for name in REUSABLE:
            for line in read(name).splitlines():
                m = USES.match(line)
                if m:
                    self.assertRegex(m.group(1), r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$", f"{name}: {line}")
                    self.assertRegex(m.group(2) or "", r"^v\d", f"{name}: no version comment: {line}")

    def test_pinned_shas_are_the_ones_the_repo_already_uses(self):
        known = set(re.findall(r"@([0-9a-f]{40})", read("merge-bot.yml") + read("repo-checks.yml")))
        self.assertTrue(known)
        checkout = re.findall(r"actions/checkout@([0-9a-f]{40})", read("rc-build.yml"))
        self.assertTrue(checkout and all(c in known for c in checkout))

    def test_workflow_call_with_a_required_toolkit_ref_and_no_other_trigger(self):
        for name in REUSABLE:
            text = read(name)
            on = text.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
            self.assertIn("  workflow_call:", on, name)
            self.assertEqual(re.findall(r"^  (\w+):", on, re.M), ["workflow_call"], f"{name} must only be workflow_call")
            self.assertRegex(on, r"toolkit_ref:\n\s+description: .*\n\s+type: string\n\s+required: true", name)

    def test_top_level_permissions_are_empty_and_jobs_grant_only_what_they_need(self):
        for name in REUSABLE + CALLERS:
            self.assertRegex(read(name), r"\npermissions: \{\}\n", name)
        gate = read("rc-merge-gate.yml")
        self.assertNotRegex(gate, r"(contents|pull-requests|issues|actions): write")
        build = read("rc-build.yml")
        build_job = build.split("\n  build:\n", 1)[1].split("\n  publish:\n", 1)[0]
        self.assertIn("contents: read", build_job)
        self.assertNotIn("write", build_job.replace("write rights", ""))   # the job that runs rc code never holds a write token
        publish = build.split("\n  publish:\n", 1)[1]
        self.assertIn("contents: write", publish)
        self.assertIn("pull-requests: write", publish)
        self.assertIn("actions: read", publish)
        self.assertNotIn("actions: read", build_job)
        self.assertNotIn("actions: write", build)

    def test_no_expression_inside_a_run_script(self):
        for name in REUSABLE + CALLERS:
            for block in run_blocks(read(name)):
                self.assertNotIn("${{", block, f"{name}: untrusted expression inside a run script:\n{block}")

    def test_gate_judges_with_the_base_commit_and_never_the_head(self):
        gate = read("rc-merge-gate.yml")
        self.assertIn("ref: ${{ steps.pr.outputs.base || github.event.pull_request.base.sha }}", gate)
        self.assertIn("--trusted-root", gate)
        self.assertIn("--config base/.botvaerk/config.json", gate)
        self.assertNotRegex(gate, r"(?m)^\s+pull_request_target:")
        self.assertNotIn("github.event.pull_request.head", gate)
        self.assertNotIn("head.sha }}", gate.replace("RUN_SHA", ""))
        self.assertIn("^[0-9]+$", gate)
        self.assertIn("stale dispatch", gate)
        self.assertIn("  merge-gate:\n    name: merge-gate\n", gate)

    def test_scripts_come_from_the_pinned_toolkit_never_from_the_checked_out_repo(self):
        for name in REUSABLE:
            text = read(name)
            self.assertIn("repository: duroflex/botvaerk", text, name)
            self.assertIn("ref: ${{ inputs.toolkit_ref }}", text, name)
            self.assertIn("PYTHONPATH: .botvaerk-toolkit/toolkit", text, name)
            self.assertNotRegex(text, r"python3 (scripts|toolkit)/", name)
            self.assertEqual(text.count("persist-credentials: false"), text.count("actions/checkout@"), name)

    def test_publish_job_does_not_check_out_rc_code(self):
        publish = read("rc-build.yml").split("\n  publish:\n", 1)[1]
        self.assertNotIn("needs.plan.outputs.sha }}\n          persist", publish.split("- name: Publish", 1)[0])
        self.assertEqual(len(re.findall(r"actions/checkout@", publish)), 1)   # only the toolkit
        self.assertNotIn("matrix.part.command", publish)

    def test_a_part_fails_its_job_by_exit_code_and_publish_reads_the_api(self):
        build = read("rc-build.yml")
        build_job, publish = build.split("\n  build:\n", 1)[1].split("\n  publish:\n", 1)
        self.assertNotIn("Show a red part", build_job)
        self.assertIn('exit "$code"', build_job)
        self.assertEqual(build_job.count("outcome=skipped\" >> \"$GITHUB_OUTPUT\""), 1)   # skipped path writes the output too
        self.assertIn("outcome=failure\" >> \"$GITHUB_OUTPUT\"", build_job)             # so does the no-command path
        self.assertIn("--run-id", publish)
        self.assertIn("BUILD_RESULT: ${{ needs.build.result }}", publish)
        self.assertIn("--result \"build=$BUILD_RESULT\"", publish)

    def test_rc_caller_grants_actions_read_for_publish(self):
        self.assertIn("      actions: read\n", read("botvaerk-rc.yml"))

    def test_part_command_goes_through_env_only(self):
        build = read("rc-build.yml")
        self.assertEqual(len(re.findall(r"matrix\.part\.command", build)), 1)
        self.assertIn("PART_COMMAND: ${{ matrix.part.command }}", build)

    def test_cut_and_sync_have_the_rights_the_dispatch_needs(self):
        for name in ("rc-cut.yml", "rc-sync-batches.yml"):
            text = read(name)
            for right in ("contents: write", "pull-requests: write", "issues: write", "actions: write"):
                self.assertIn(f"      {right}", text, f"{name}: {right}")


class CallerTest(unittest.TestCase):
    def test_callers_call_existing_reusable_files_by_relative_path(self):
        for name in CALLERS:
            for ref in re.findall(r"uses: \./\.github/workflows/(\S+)", read(name)):
                self.assertTrue(os.path.isfile(os.path.join(WF, ref)), f"{name} calls missing {ref}")
        self.assertIn("uses: ./.github/workflows/rc-merge-gate.yml", read("botvaerk-merge-gate.yml"))
        self.assertIn("uses: ./.github/workflows/rc-build.yml", read("botvaerk-rc.yml"))
        self.assertIn("uses: ./.github/workflows/rc-cut.yml", read("botvaerk-cut-rc.yml"))
        self.assertIn("uses: ./.github/workflows/rc-sync-batches.yml", read("botvaerk-sync-batches.yml"))
        self.assertIn("uses: ./.github/workflows/merge-bot.yml", read("botvaerk-merge-bot.yml"))

    def test_callers_pass_only_inputs_the_reusable_workflow_declares(self):
        for caller, reusable in (("botvaerk-merge-gate.yml", "rc-merge-gate.yml"), ("botvaerk-rc.yml", "rc-build.yml"),
                                 ("botvaerk-cut-rc.yml", "rc-cut.yml"), ("botvaerk-sync-batches.yml", "rc-sync-batches.yml"),
                                 ("botvaerk-merge-bot.yml", "merge-bot.yml")):
            declared = set(re.findall(r"^      (\w+):\n        description:", read(reusable), re.M))
            given = set(re.findall(r"^      (\w+):", read(caller).split("\n    with:\n", 1)[1].split("\n  wake:\n", 1)[0], re.M))
            self.assertTrue(given, caller)
            self.assertLessEqual(given, declared, f"{caller} passes undeclared input(s): {given - declared}")
            required = set(re.findall(r"^      (\w+):\n        description:.*\n        type: \w+\n        required: true", read(reusable), re.M))
            self.assertLessEqual(required, given, f"{caller} misses required input(s): {required - given}")

    def test_gate_caller_is_pull_request_not_target_and_names_the_pr_in_the_title(self):
        gate = read("botvaerk-merge-gate.yml")
        self.assertIn('run-name: "merge gate #${{ inputs.pr || github.event.pull_request.number }}"', gate)
        self.assertNotRegex(gate, r"(?m)^  pull_request_target:")
        self.assertRegex(gate, r"(?m)^  pull_request:")
        self.assertRegex(gate, r"pr:\n\s+description: .*\n\s+type: string\n\s+required: true")
        self.assertIn("toolkit_ref: main", gate)

    def test_merge_bot_requires_the_gate_by_its_reported_name_and_watches_its_workflow(self):
        bot = read("botvaerk-merge-bot.yml")
        self.assertRegex(bot, r"required_checks: \|\n(\s+\S.*\n)*\s+gate / merge-gate\n")
        self.assertIn('"merge gate"', bot)
        self.assertIn("accept_dispatch_runs: true", bot)
        self.assertIn("""merge_methods: '[{"base":"batch/*","head":"main","method":"merge"}]'""", bot)
        self.assertIn("name: merge gate\n", read("botvaerk-merge-gate.yml"))
        # the required job names that exist in this repo's PR workflows
        for needle, wf in (("repo checks", "repo-checks.yml"), ("changelog fragments", "changelog-fragments.yml"),
                           ("gitleaks", "secret-scan.yml")):
            self.assertIn(f"name: {needle}\n", read(wf))
        # the router the bot dispatches exists and dispatches the rc caller
        self.assertIn("post_merge_workflow: botvaerk-post-merge.yml", bot)
        self.assertIn("gh workflow run botvaerk-rc.yml", read("botvaerk-post-merge.yml"))

    def test_dispatched_check_workflows_can_be_dispatched(self):
        for name in ("botvaerk-cut-rc.yml", "botvaerk-sync-batches.yml"):
            text = read(name)
            for wf in re.findall(r"check_workflows: (\S+)", text):
                self.assertIn("\n  workflow_dispatch:", read(wf), f"{name} dispatches {wf} which has no workflow_dispatch")
            self.assertIn("pr_input_workflows: botvaerk-merge-gate.yml", text)

    def test_rc_caller_parts_are_valid_and_cover_what_ci_runs(self):
        text = read("botvaerk-rc.yml")
        block = text.split("parts: |\n", 1)[1]
        parts = parse_parts("\n".join(l[8:] for l in block.splitlines()))
        self.assertEqual([p["name"] for p in parts], ["repo-tests", "plugin-checks"])
        self.assertTrue(all(p["required"] and p["command"] for p in parts))
        ci = read("repo-checks.yml")
        for p in parts:
            for cmd in p["command"].split(" && "):
                self.assertIn(cmd, ci, f"{p['name']}: '{cmd}' is not a step of repo-checks.yml")


class OwnConfigTest(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, ".botvaerk", "config.json"), encoding="utf-8") as f:
            self.cfg = json.load(f)

    def judge(self, head, base, user="duroflex", files=("src/app.py",)):
        ctx = FixtureContext({"pr": {"head_ref": head, "base_ref": base, "user": user, "body": ""}, "config": self.cfg,
                              "changed_files": list(files)})
        return BaseAllowed().run(ctx).status

    def test_the_engine_accepts_the_config(self):
        self.assertEqual(self.cfg["owner"], "duroflex")
        self.assertIn("release", self.cfg["protected_branches"])

    def test_flow_is_allowed_and_everything_else_is_not(self):
        self.assertEqual(self.judge("claude/feat-1-x", "batch/1-x"), Status.PASS)
        self.assertEqual(self.judge("batch/1-x", "rc/2026-12-10"), Status.PASS)
        self.assertEqual(self.judge("rc/2026-12-10", "main"), Status.PASS)
        self.assertEqual(self.judge("dependabot/pip/x", "main", "dependabot[bot]"), Status.PASS)
        for head, base, user in (("batch/1-x", "main", "duroflex"),
                                 ("claude/feat-1-x", "rc/2026-12-10", "duroflex"), ("claude/feat-1-x", "claude/feat-2-y", "duroflex"),
                                 ("batch/1-x", "batch/2-y", "duroflex"), ("rc/2026-12-10", "batch/1-x", "duroflex"),
                                 ("dependabot/pip/x", "main", "someone-else"), ("dependabot/pip/x", "batch/1-x", "dependabot[bot]"),
                                 ("feature/x", "main", "duroflex")):
            self.assertEqual(self.judge(head, base, user), Status.FAIL, (head, base, user))

    def test_the_sync_pr_main_to_batch_is_allowed_for_the_actions_bot_only(self):
        self.assertEqual(self.judge("main", "batch/1-x", "github-actions[bot]"), Status.PASS)
        self.assertEqual(self.judge("main", "batch/1-x", "duroflex"), Status.FAIL)
        self.assertEqual(self.judge("main", "batch/1-x", "someone-else"), Status.FAIL)
        self.assertEqual(self.judge("main", "rc/2026-12-10", "github-actions[bot]"), Status.FAIL)

    def test_claude_goes_straight_to_main_only_for_owner_paths(self):
        for f in (".github/workflows/x.yml", ".github/actions/a/action.yml", ".botvaerk/config.json",
                  "toolkit/botvaerk_rc/cut_rc.py", "CODEOWNERS", ".github/CODEOWNERS"):
            self.assertEqual(self.judge("claude/feat-1-x", "main", files=["README.md", f]), Status.PASS, f)
        for files in (["README.md"], ["docs/x.md", "scripts/a.py"], []):
            self.assertEqual(self.judge("claude/feat-1-x", "main", files=files), Status.FAIL, files)
        self.assertEqual(self.judge("claude/feat-1-x", "batch/1-x", files=["README.md"]), Status.PASS)

    def test_the_protected_paths_match_what_the_merge_bot_refuses(self):
        from botvaerk_merge_bot import PROTECTED_PREFIXES
        globs = self.cfg["params"]["build.base-allowed"]["allowed_bases"][0]["base_paths"]["main"]
        for prefix in PROTECTED_PREFIXES:
            probe = prefix + "x" if prefix.endswith("/") else prefix
            self.assertTrue(any(fnmatch.fnmatchcase(probe, g) for g in globs), probe)

if __name__ == "__main__":
    unittest.main()
