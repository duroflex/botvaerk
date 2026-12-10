"""Wiring tests: the required checks of the merge bot can be dispatched for a PR the bot opened itself (#128).

Text checks like test_rc_workflows.py (no YAML parser). They fail when a workflow loses its dispatch input, its
run-name, its stale-dispatch refusal, or starts taking rules from the dispatched head branch instead of the base sha."""
import os
import re
import unittest

from botvaerk_rc.gh_dispatch import parse_dispatch_lists

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
WF = os.path.join(ROOT, ".github", "workflows")
CHECKS = {"repo-checks.yml": "repo checks", "changelog-fragments.yml": "changelog fragments", "secret-scan.yml": "secret scan"}
JOBS = {"repo-checks.yml": "repo checks", "changelog-fragments.yml": "changelog fragments", "secret-scan.yml": "gitleaks"}
CALLERS = ("botvaerk-cut-rc.yml", "botvaerk-sync-batches.yml")


def read(name):
    with open(os.path.join(WF, name), encoding="utf-8") as f:
        return f.read()


class DispatchableChecksTest(unittest.TestCase):
    def test_dispatch_trigger_with_pr_input(self):
        for wf in CHECKS:
            text = read(wf)
            m = re.search(r"\n  workflow_dispatch:\n    inputs:\n      pr:\n(?P<b>(?:        .*\n)+)", text)
            self.assertTrue(m, f"{wf}: workflow_dispatch needs an input pr")
            self.assertIn("type: string", m.group("b"), wf)

    def test_run_name_names_the_pr_like_gh_dispatch_matches_it(self):
        for wf, name in CHECKS.items():
            text = read(wf)
            m = re.search(r"^run-name: (.*)$", text, re.M)
            self.assertTrue(m, f"{wf}: run-name missing")
            self.assertTrue(m.group(1).startswith(name), wf)
            self.assertIn("' #{0}'", m.group(1), f"{wf}: run-name must contain ' #<PR>'")
            self.assertIn("inputs.pr", m.group(1), wf)

    def test_job_names_stay_the_required_check_names(self):
        for wf, job in JOBS.items():
            self.assertIn(f"    name: {job}\n", read(wf))

    def test_pr_is_read_from_the_api_digits_only_and_stale_dispatch_refused(self):
        for wf in CHECKS:
            text = read(wf)
            self.assertIn("if: github.event_name == 'workflow_dispatch' && inputs.pr != ''", text, wf)
            self.assertIn('[[ "$PR" =~ ^[0-9]+$ ]]', text, wf)
            self.assertIn("PR: ${{ inputs.pr }}", text, wf)
            self.assertIn('[ "$head" != "$RUN_SHA" ]', text, wf)
            self.assertIn("stale dispatch", text, wf)
            self.assertIn('[ "$state" != "open" ]', text, wf)
            self.assertIn("pull-requests: read", text, wf)

    def test_input_is_never_interpolated_into_a_script(self):
        for wf in CHECKS:
            text = read(wf)
            for m in re.finditer(r"^(\s*)run:\s*(.*)$", text, re.M):
                indent = len(m.group(1))
                block = [m.group(2)]
                if m.group(2) in ("|", ">", "|-", ">-"):
                    block = []
                    for line in text[m.end():].split("\n")[1:]:
                        if line.strip() and len(line) - len(line.lstrip()) <= indent:
                            break
                        block.append(line)
                self.assertNotIn("${{", "\n".join(block), f"{wf}: expression inside a run script")

    def test_no_persisted_credentials(self):
        for wf in CHECKS:
            text = read(wf)
            self.assertEqual(text.count("actions/checkout@"), text.count("persist-credentials: false"), wf)
            self.assertNotIn("pull_request_target", text, wf)
            self.assertIn("\npermissions: {}\n", text, wf)
            self.assertNotIn("write", re.sub(r"#.*", "", text.split("permissions: {}", 1)[1]).replace("persist-credentials", ""), wf)

    def test_rules_and_scripts_come_from_the_base_sha_on_dispatch(self):
        rc = read("repo-checks.yml")
        self.assertIn("ref: ${{ steps.pr.outputs.base }}\n          path: trusted-base", rc)
        self.assertIn("python3 trusted-base/scripts/check_pr_body.py", rc)
        self.assertIn("--trusted-root trusted-base", rc)
        self.assertIn("startsWith(steps.pr.outputs.head_ref, 'claude/')", rc)
        cf = read("changelog-fragments.yml")
        self.assertIn("ref: ${{ steps.pr.outputs.base }}", cf)
        self.assertIn("python3 trusted-base/scripts/check_fragments.py", cf)
        self.assertIn('git diff --name-only "$BASE_SHA...HEAD"', cf)
        # the pull_request path keeps running the checked-out script as before
        self.assertIn("run: python3 scripts/check_fragments.py", cf)
        self.assertIn("run: python3 scripts/check_pr_body.py", rc)
        # refresh-open-prs dispatches repo checks without pr: it must still run the tests
        self.assertIn('        default: ""', rc)
        self.assertIn("        required: false", rc)

    def test_existing_triggers_are_kept(self):
        self.assertIn("  push:\n    branches: [main]", read("repo-checks.yml"))
        self.assertIn("types: [opened, edited, reopened, synchronize, labeled, unlabeled]", read("changelog-fragments.yml"))
        ss = read("secret-scan.yml")
        self.assertIn("  pull_request:\n", ss)
        self.assertIn("cron:", ss)


class CallersTest(unittest.TestCase):
    def test_callers_dispatch_every_required_check_with_pr_input(self):
        want = {"botvaerk-merge-gate.yml", *CHECKS}
        for name in CALLERS:
            text = read(name)
            lists = {}
            for key in ("check_workflows", "pr_input_workflows"):
                m = re.search(rf"^\s*{key}: (.+)$", text, re.M)
                self.assertTrue(m, f"{name}: {key}")
                lists[key] = m.group(1)
            workflows, pr_input = parse_dispatch_lists(lists["check_workflows"], lists["pr_input_workflows"])
            self.assertEqual(set(workflows), want, name)
            self.assertEqual(set(pr_input), want, name)
            for wf in workflows:
                self.assertIn("\n  workflow_dispatch:", read(wf), f"{name} dispatches {wf} without workflow_dispatch")

    def test_required_checks_of_the_merge_bot_are_covered(self):
        bot = read("botvaerk-merge-bot.yml")
        block = bot.split("required_checks: |\n", 1)[1].split("\n      ")[0:6]
        for job in JOBS.values():
            self.assertIn(job, bot)
        self.assertTrue(block)


class BranchPolicyTest(unittest.TestCase):
    def test_rc_flow_heads_are_exempt_in_script_and_workflow(self):
        sh = open(os.path.join(ROOT, ".github", "scripts", "branch_policy.sh"), encoding="utf-8").read()
        wf = read("branch-policy.yml")
        for text in (sh, wf):
            self.assertIn('case "$HEAD_REF" in batch/*|rc/*|main) echo "ok: RC flow branch"; exit 0 ;; esac', text)
        # the exemption comes before the claude/ prefix rule, which stays
        self.assertLess(sh.index("batch/*|rc/*|main"), sh.index('"$PREFIX"*) ;;'))
        self.assertIn('Branch \'$HEAD_REF\' must start with', sh)


if __name__ == "__main__":
    unittest.main()
