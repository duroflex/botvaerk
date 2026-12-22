"""`build.pipefail`: a workflow step must not lose a failure in a pipe (#404)."""
import glob
import os
import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_pipefail import Pipefail, problems
from botvaerk_checks.context.fixture import FixtureContext
from botvaerk_checks.lib.pipes import lost_failures

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
WF = ".github/workflows/ci.yml"


def workflow(run, step="", job="", top="", runs_on="ubuntu-latest"):
    body = "".join(f"          {line}\n" for line in run.split("\n"))
    return (f"on: pull_request\n{top}jobs:\n  check:\n    runs-on: {runs_on}\n{job}    steps:\n"
            f"      - name: Check\n{step}        run: |\n{body}")


def run(text, path=WF):
    return Pipefail().run(FixtureContext({"changed_files": [path], "files": {path: text}}))


# The pattern of the issue: the step stayed green while the script exited 1.
BAD = 'python3 scripts/check.py | tee -a "$GITHUB_STEP_SUMMARY"'


class CheckTest(unittest.TestCase):
    def test_fail_on_the_pattern_of_the_issue(self):
        r = run(workflow(BAD))
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn(f"{WF} job check, step 'Check': `python3 | tee`", r.findings[0])

    def test_pass_with_pipefail(self):
        for text in (workflow("set -o pipefail\n" + BAD), workflow("set -euo pipefail\n" + BAD),
                     workflow(BAD, step="        shell: bash\n"),
                     workflow(BAD, step="        shell: bash -eo pipefail {0}\n"),
                     workflow(BAD, job="    defaults:\n      run:\n        shell: bash\n"),
                     workflow(BAD, top="defaults:\n  run:\n    shell: bash\n")):
            with self.subTest(text=text):
                self.assertEqual(run(text).status, Status.PASS)

    def test_fail_with_a_shell_without_pipefail(self):
        for step in ("        shell: sh\n", "        shell: bash -e {0}\n"):
            self.assertEqual(run(workflow(BAD, step=step)).status, Status.FAIL)

    def test_step_shell_wins_over_the_default(self):
        text = workflow(BAD, step="        shell: sh\n", top="defaults:\n  run:\n    shell: bash\n")
        self.assertEqual(run(text).status, Status.FAIL)

    def test_other_languages_and_windows_are_not_judged(self):
        self.assertEqual(run(workflow(BAD, step="        shell: pwsh\n")).status, Status.PASS)
        self.assertEqual(run(workflow(BAD, runs_on="windows-latest")).status, Status.PASS)

    def test_one_line_run(self):
        self.assertEqual(run("jobs:\n  a:\n    steps:\n      - run: ./c.sh | head -5\n").status, Status.FAIL)

    def test_composite_action(self):
        path = ".github/actions/x/action.yml"
        text = "runs:\n  using: composite\n  steps:\n    - run: ./c.sh | tee log\n      shell: sh\n"
        self.assertEqual(run(text, path).status, Status.FAIL)
        self.assertEqual(run(text.replace("shell: sh", "shell: bash"), path).status, Status.PASS)

    def test_skip_without_a_workflow_change(self):
        r = run("x", "README.md")
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])

    def test_skip_a_deleted_workflow(self):
        ctx = FixtureContext({"changed_files": [WF], "files": {}})
        self.assertEqual(Pipefail().run(ctx).status, Status.SKIP)

    def test_warn_on_a_file_the_reader_refuses(self):
        r = run("jobs: &a\n  x: 1\n")
        self.assertEqual(r.status, Status.WARN)
        self.assertIn(WF, r.findings[0])


class ScriptTest(unittest.TestCase):
    def assert_lost(self, *scripts):
        for s in scripts:
            with self.subTest(script=s):
                self.assertTrue(lost_failures(s))

    def assert_fine(self, *scripts):
        for s in scripts:
            with self.subTest(script=s):
                self.assertEqual(lost_failures(s), [])

    def test_lost(self):
        self.assert_lost(
            BAD, "./c.sh 2>&1 | tee log", "./c.sh |& tee log", "./c.sh |\n  tee log", "./c.sh \\\n  | tee log",
            "./c.sh\n| tee log", "./c.sh | head -n1", "./c.sh | grep ok", "./c.sh | sort | head -1",
            "echo x | ./c.sh | tee log", "printf x | jq . | head", "x=$(./c.sh | head -1)", 'echo "v=$(./c.sh | grep a)"',
            "v=`./c.sh | head -1`", "if ./c.sh | tee log; then echo ok; fi", "if true; then ./c.sh | tee log; fi",
            "./c.sh | sudo tee /etc/x", "./c.sh | /usr/bin/tee log", "{ echo a; ./c.sh; } | tee log",
            "(set -o pipefail)\n./c.sh | tee log", "./c.sh | tee log\nset -o pipefail",
            "set -o pipefail\nset +o pipefail\n./c.sh | tee log", "case $x in a) ./c.sh | tee log ;; esac",
            "./c.sh | grep -q ok\necho done", "cat <<EOF\ntext\nEOF\n./c.sh | tee log",
            "./c.sh --ref ${{ inputs.ref || 'main' }} | tee log", "./c.sh | tee log || echo failed")

    def test_fine(self):
        self.assert_fine(
            'echo "a" | tee -a "$GITHUB_STEP_SUMMARY"', 'printf %s "$R" | grep -Eq "^x$" || exit 1',
            'printf %s "$R" | tr a b | grep b', "{ echo a; echo b; } | tee -a f", "if ./c.sh | grep -q ok; then :; fi",
            "if ! python3 -m x --help | grep -q -- '--qa'; then exit 1; fi", "while ./c.sh | grep -q busy; do sleep 1; done",
            "./c.sh | grep -q ok && echo ok", "n=$(./c.sh | grep x || true)", "./c.sh | tee log || :",
            "set -o pipefail\n./c.sh | tee log", "set -e -o pipefail\nx=$(./c.sh | head -1)",
            './c.sh | tee log\nexit "${PIPESTATUS[0]}"', "./c.sh || grep x f", "# ./c.sh | tee log", "echo './c.sh | tee log'",
            'echo "run: ./c.sh | tee log"', "cat <<'EOF' > f\n./c.sh | tee log\nEOF", "case $x in head|tee|grep) : ;; esac",
            "[[ $x =~ a|grep ]] && echo y", "./c.sh >| log", "./c.sh | wc -l", "./c.sh | xargs grep x", "echo 'open | tee")


class BotvaerkWorkflowsTest(unittest.TestCase):
    def test_own_workflows_pass(self):
        paths = glob.glob(os.path.join(ROOT, ".github", "workflows", "*.yml"))
        self.assertTrue(paths)
        for p in paths:
            with self.subTest(file=os.path.basename(p)), open(p, encoding="utf-8") as f:
                self.assertEqual(problems(".github/workflows/" + os.path.basename(p), f.read()), [])


if __name__ == "__main__":
    unittest.main()
