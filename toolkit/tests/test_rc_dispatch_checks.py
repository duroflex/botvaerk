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
            self.assertTrue(m.group(1).startswith('"' + name), f"{wf}: run-name must be double-quoted (' #' is a YAML comment)")
            self.assertTrue(m.group(1).endswith('"'), wf)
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
            # the only write right is `actions: write` of the final `wake` job (#175), which has no steps and no checkout
            body = re.sub(r"#.*", "", text.split("permissions: {}", 1)[1]).replace("persist-credentials", "")
            self.assertEqual(body.count("write"), body.count("      actions: write"), wf)
            # plus the `wake-next` job of the next flow (#219), which also has no steps
            wakes = ("\n  wake:\n" in body) + ("\n  wake-next:\n" in body)
            self.assertEqual(body.count("      actions: write"), wakes, wf)
            if wakes:
                first = min(i for i in (body.find("\n  wake:\n"), body.find("\n  wake-next:\n")) if i >= 0)
                self.assertNotIn("write", body[:first], wf)

    def test_rules_and_scripts_come_from_the_base_sha_on_dispatch(self):
        rc = read("repo-checks.yml")
        self.assertIn("ref: ${{ steps.pr.outputs.base }}\n          path: trusted-base", rc)
        self.assertIn("--only build.pr-closes", rc)
        self.assertIn("--only build.pr-evidence", rc)
        self.assertIn('--trusted-root "$GITHUB_WORKSPACE/trusted-base"', rc)
        self.assertIn("startsWith(steps.pr.outputs.head_ref, 'claude/')", rc)
        cf = read("changelog-fragments.yml")
        self.assertIn("ref: ${{ steps.pr.outputs.base }}", cf)
        self.assertIn("python3 trusted-base/scripts/check_fragments.py", cf)
        self.assertIn('git diff --name-only "$BASE_SHA...HEAD"', cf)
        # the pull_request path keeps running the checked-out script as before
        self.assertIn("run: python3 scripts/check_fragments.py", cf)
        # repo checks judges the description and the base with the base sha's code, before any head code runs and
        # only these steps get a token
        self.assertEqual(rc.count("working-directory: trusted-base"), 3)
        order = [rc.index(x) for x in ("name: PR description closes", "name: Base branch allowed", "name: Script tests")]
        self.assertEqual(order, sorted(order))
        head_part = rc.split("name: Script tests", 1)[1]
        self.assertNotIn("GH_TOKEN", head_part)
        self.assertNotIn("github.token", head_part)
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
            self.assertIn('if [ "${SAME_REPO:-}" = "true" ]; then', text)
            self.assertIn('case "$HEAD_REF" in batch/*|rc/*|main|next) echo "ok: RC flow branch"; exit 0 ;; esac', text)
        # a fork's own main/batch/* is still judged: the flag comes from the event, through env
        self.assertIn("|| github.event.pull_request.head.repo.full_name == github.repository }}", wf)  # SAME_REPO; the dispatch path reads it from the API (#225)
        # the exemption comes before the claude/ prefix rule, which stays
        self.assertLess(sh.index("batch/*|rc/*|main"), sh.index('"$PREFIX"*) ;;'))
        self.assertIn('Branch \'$HEAD_REF\' must start with', sh)


PLAIN_KEYS = ("run-name", "name", "description")
KEY_LINE = re.compile(r"^\s*(?:- )?(run-name|name|description):[ \t]+(\S.*)$")


def plain_scalar_problems(text):
    """Stdlib lint for what PyYAML rejects or truncates: a plain (unquoted) scalar with ' #' (comment) or ': '
    (mapping) on name, run-name and description lines. Block scalars (| >) and quoted values are fine."""
    problems = []
    for n, line in enumerate(text.splitlines(), 1):
        m = KEY_LINE.match(line)
        if not m:
            continue
        value = m.group(2).strip()
        if value[0] in "\"'|>[{&*!":
            continue
        if " #" in value or ": " in value:
            problems.append(f"line {n}: {line.strip()[:80]}")
    return problems


class WorkflowSyntaxTest(unittest.TestCase):
    def workflows(self):
        return sorted(n for n in os.listdir(WF) if n.endswith(".yml"))

    def test_no_unquoted_scalar_with_comment_or_colon(self):
        for name in self.workflows():
            self.assertEqual(plain_scalar_problems(read(name)), [], name)

    def test_lint_catches_the_broken_forms(self):
        self.assertTrue(plain_scalar_problems("run-name: merge gate #${{ inputs.pr }}"))
        self.assertTrue(plain_scalar_problems("run-name: repo checks${{ format(' #{0}', 1) }}"))
        self.assertTrue(plain_scalar_problems("      - name: Checkout base (dispatch with pr: the sha)"))
        self.assertTrue(plain_scalar_problems("        description: each with `on: workflow_dispatch` here"))
        self.assertEqual(plain_scalar_problems('run-name: "merge gate #${{ inputs.pr }}"'), [])
        self.assertEqual(plain_scalar_problems("name: repo checks"), [])
        self.assertEqual(plain_scalar_problems("description: Branch prefix"), [])

    def test_every_workflow_parses_with_pyyaml(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML not installed (the stdlib lint above still runs)")
        for name in self.workflows():
            with self.subTest(name):
                doc = yaml.safe_load(read(name))
                self.assertIsInstance(doc, dict)
                self.assertIn("jobs", doc)


if __name__ == "__main__":
    unittest.main()
