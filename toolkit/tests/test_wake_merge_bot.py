"""The wake job (#175): a dispatched check workflow wakes the merge bot, because a GITHUB_TOKEN dispatch fires no workflow_run
event. Workflow files are read as text (no PyYAML needed): the guarantees are small and structural."""
import os
import re
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".github", "workflows")
REUSABLE = "wake-merge-bot.yml"
CALLERS = {  # file -> the job(s) the wake waits for
    "botvaerk-merge-gate.yml": "gate",
    "changelog-fragments.yml": "fragments",
    "secret-scan.yml": "gitleaks",
    "repo-checks.yml": "checks",
}


def read(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return f.read()


def run_blocks(text):
    """The text of every `run: |` block."""
    out, lines, i = [], text.splitlines(), 0
    while i < len(lines):
        m = re.match(r"^(\s*)(- )?run:\s*(.*)$", lines[i])
        if m:
            indent = len(m.group(1)) + (2 if m.group(2) else 0)
            block = [m.group(3)]
            i += 1
            while i < len(lines) and (not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip()) > indent):
                block.append(lines[i])
                i += 1
            out.append("\n".join(block))
            continue
        i += 1
    return out


def job_block(text, job):
    m = re.search(r"^  %s:\n((?:(?:    .*)?\n)+)" % re.escape(job), text + "\n", re.M)
    assert m, f"job {job} missing"
    return m.group(1)


class ReusableWake(unittest.TestCase):
    def setUp(self):
        self.text = read(REUSABLE)

    def test_only_workflow_call_trigger(self):
        self.assertRegex(self.text, r"(?m)^on:\n  workflow_call:\n")
        for other in ("pull_request", "pull_request_target", "push", "schedule", "workflow_dispatch", "workflow_run"):
            self.assertNotRegex(self.text, r"(?m)^  %s:" % other)

    def test_top_level_permissions_empty(self):
        self.assertRegex(self.text, r"(?m)^permissions: \{\}$")

    def test_permissions_exactly_actions_write(self):
        job = job_block(self.text, "wake")
        m = re.search(r"^    permissions:\n((?:      .*\n)+)", job, re.M)
        self.assertIsNotNone(m)
        rights = dict(re.findall(r"^      ([a-z-]+):\s*(\w+)", m.group(1), re.M))
        self.assertEqual(rights, {"actions": "write"})

    def test_single_job_no_checkout_no_secrets(self):
        self.assertEqual(re.findall(r"(?m)^  ([a-z-]+):$", self.text.split("\njobs:\n", 1)[1]), ["wake"])
        self.assertNotIn("actions/checkout", self.text)
        self.assertNotRegex(self.text, r"(?m)^\s+- uses:")
        self.assertNotIn("secrets.", self.text)
        self.assertNotRegex(self.text, r"(?m)^\s+secrets:")

    def test_no_expression_in_run_blocks(self):
        blocks = run_blocks(self.text)
        self.assertEqual(len(blocks), 1)
        self.assertNotIn("${{", blocks[0])

    def test_inputs_and_default_branch_come_through_env(self):
        for line in ("GH_TOKEN: ${{ github.token }}", "GH_REPO: ${{ github.repository }}", "PR: ${{ inputs.pr }}",
                     "BOT: ${{ inputs.bot_workflow }}", "DEFAULT_BRANCH: ${{ github.event.repository.default_branch }}"):
            self.assertIn(line, self.text)

    def test_runs_on_input_defaults_to_ubuntu_latest_and_feeds_runs_on(self):
        m = re.search(r"(?m)^      runs_on:\n((?:        .*\n)+)", self.text)
        self.assertIsNotNone(m)
        self.assertRegex(m.group(1), r"(?m)^        type: string$")
        self.assertRegex(m.group(1), r"(?m)^        required: false$")
        self.assertRegex(m.group(1), r"(?m)^        default: ubuntu-latest$")
        self.assertRegex(job_block(self.text, "wake"), r"(?m)^    runs-on: \$\{\{ inputs\.runs_on \}\}")
        self.assertNotIn("runs-on: ubuntu-latest", self.text)
        self.assertEqual(self.text.count("inputs.runs_on"), 1)   # only in `runs-on:`, never in env or a run: line
        self.assertNotIn("runs_on", run_blocks(self.text)[0])

    def test_validation_regexes(self):
        run = run_blocks(self.text)[0]
        self.assertIn(r'[[ "$PR" =~ ^[0-9]{1,9}$ ]]', run)
        self.assertIn(r'[[ "$BOT" =~ ^[A-Za-z0-9._-]+\.ya?ml$ ]]', run)
        self.assertLess(run.index('"$PR" =~'), run.index("gh workflow run"))
        self.assertLess(run.index('"$BOT" =~'), run.index("gh workflow run"))

    def test_dispatches_the_default_branch_as_full_sweep_without_pr(self):
        run = run_blocks(self.text)[0]
        self.assertIn('gh workflow run "$BOT" --ref "$DEFAULT_BRANCH"; then', run)
        self.assertNotRegex(run, r"-[fF]\s")          # no input at all: one pending slot, so the wake must sweep everything
        self.assertNotIn("pr=", run)
        self.assertIn("::notice::woke merge bot after checks for PR #$PR", run)
        self.assertNotIn("github.ref", self.text.replace("# ", ""))
        self.assertNotIn("head_ref", self.text)

    def test_failures_warn_and_never_fail(self):
        run = run_blocks(self.text)[0]
        self.assertGreaterEqual(run.count("::warning::"), 4)   # bad pr, bad bot, no default branch, failed dispatch
        self.assertNotIn("::error::", run)
        self.assertNotRegex(run, r"exit [1-9]")
        self.assertNotIn("set -e", run)


class CallerWakeJobs(unittest.TestCase):
    def test_every_dispatched_check_has_a_wake_job(self):
        for name, needs in CALLERS.items():
            text = read(name)
            self.assertIn("workflow_dispatch:", text, name)
            job = job_block(text, "wake")
            self.assertIn(f"needs: [{needs}]", job, name)
            self.assertIn("if: ${{ !cancelled() && github.event_name == 'workflow_dispatch' && inputs.pr != '' }}", job, name)
            self.assertIn(f"uses: ./.github/workflows/{REUSABLE}", job, name)
            self.assertIn("pr: ${{ inputs.pr }}", job, name)
            self.assertIn("bot_workflow: botvaerk-merge-bot.yml", job, name)

    def test_wake_with_keys_equal_reusable_inputs(self):
        declared = set(re.findall(r"(?m)^      ([a-z_]+):\n        description:", re.search(r"(?ms)^on:\n  workflow_call:\n    inputs:\n(.*?)^permissions:", read(REUSABLE)).group(1)))
        self.assertEqual(declared, {"pr", "bot_workflow", "runs_on"})
        required = declared - {"runs_on"}   # runs_on is optional (default ubuntu-latest): the four botvaerk callers pass none
        for name in CALLERS:   # the four botvaerk callers pass no runs_on; a caller may add it (optional input)
            job = job_block(read(name), "wake")
            self.assertRegex(job, r"(?m)^    uses: \./\.github/workflows/%s$" % re.escape(REUSABLE), name)
            m = re.search(r"^    with:\n((?:      .*\n)+)", job, re.M)
            self.assertIsNotNone(m, name)
            self.assertEqual(set(re.findall(r"^      ([A-Za-z_-]+):", m.group(1), re.M)), required, name)

    def test_wake_job_has_exactly_actions_write(self):
        for name in CALLERS:
            job = job_block(read(name), "wake")
            m = re.search(r"^    permissions:\n((?:      .*\n)+)", job, re.M)
            self.assertIsNotNone(m, name)
            self.assertEqual(dict(re.findall(r"^      ([a-z-]+):\s*(\w+)", m.group(1), re.M)), {"actions": "write"}, name)

    def test_wake_is_last_job_and_not_a_required_check_name(self):
        for name in CALLERS:
            text = read(name)
            jobs = re.findall(r"(?m)^  ([a-z-]+):$", text.split("\njobs:\n", 1)[1])
            self.assertEqual([j for j in jobs if j != "wake-next"][-1], "wake", name)   # wake-next (#219) may follow
            self.assertNotRegex(job_block(text, "wake"), r"(?m)^    name:")

    def test_top_level_permissions_stay_empty(self):
        for name in CALLERS:
            self.assertRegex(read(name), r"(?m)^permissions: \{\}$", name)

    def test_wake_target_exists_and_is_dispatchable_without_pr(self):
        bot = read("botvaerk-merge-bot.yml")
        self.assertRegex(bot, r"(?m)^  workflow_dispatch:\n    inputs:\n      pr:")
        self.assertIn("github.ref == format('refs/heads/{0}', github.event.repository.default_branch)", bot)
        # the wake sends no `pr`, so the input must stay optional
        m = re.search(r"(?m)^  workflow_dispatch:\n    inputs:\n      pr:\n((?:        .*\n)+)", bot)
        self.assertIsNotNone(m)
        block = m.group(1)
        self.assertRegex(block, r'(?m)^        default: ""\s*$')
        self.assertNotRegex(block, r"(?m)^        required:\s*true")


if __name__ == "__main__":
    unittest.main()
