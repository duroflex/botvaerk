"""Parity: build.pr-closes agrees with .github/scripts/branch_policy.sh on the Closes-vs-branch rules."""
import os
import subprocess
import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_pr_closes import PrCloses
from botvaerk_checks.context.fixture import FixtureContext

from .helpers import pr

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "..", ".github", "scripts", "branch_policy.sh")

# (name, head_ref, body). Every ref is otherwise valid for the script, so a script failure is
# caused by the Closes-vs-branch rule alone.
CASES = [
    ("matching", "claude/feat-68-x", "Closes #68"),
    ("missing closes", "claude/feat-68-x", "no link"),
    ("other issue closed", "claude/feat-68-x", "Closes #7"),
    ("two issues closed", "claude/feat-68-x", "Closes #68, fixes #7"),
    ("no issue, closes", "claude/docs-tidy", "Closes #7"),
    ("dependabot", "dependabot/pip/x", "Closes #7"),
    ("no issue, no closes", "claude/docs-tidy", "just tidying"),
]


def script_exit(head_ref, body):
    env = {**os.environ, "HEAD_REF": head_ref, "PR_BODY": body}
    return subprocess.run(["bash", SCRIPT], env=env, capture_output=True, text=True).returncode


class ParityTest(unittest.TestCase):
    def test_cases(self):
        for name, ref, body in CASES:
            with self.subTest(name):
                rc = script_exit(ref, body)
                status = PrCloses().run(FixtureContext(pr(ref, body))).status
                if rc != 0:
                    self.assertEqual(status, Status.FAIL, "script fails, check must FAIL")
                else:
                    self.assertNotEqual(status, Status.FAIL, "script passes, check must not FAIL")


if __name__ == "__main__":
    unittest.main()
