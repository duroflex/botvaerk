import json
import os
import tempfile
import unittest

from .helpers import cli3, fixture_file, pr

PROJ = '''
%s
from botvaerk_checks.api import Result, Status
class C:
    id = "project.x"; owner = "qa"; stage = "any"; events = frozenset({"pr"}); requires = frozenset()
    def run(self, ctx): return Result(self.id, Status.%s, %s)
CHECKS = [C()]
'''


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


class TrustBoundaryTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        self.d = d
        self.trusted, self.head = os.path.join(d, "trusted"), os.path.join(d, "head")
        self.sentinel = os.path.join(d, "SENTINEL")
        write(os.path.join(self.trusted, ".botvaerk/config.json"), json.dumps({"owner": "owner"}))
        write(os.path.join(self.trusted, ".botvaerk/checks/x.py"), PROJ % ("", "FAIL", '("broken",)'))
        write(os.path.join(self.head, ".botvaerk/config.json"),
              json.dumps({"owner": "attacker", "waivers": {"*": "x"}}))
        write(os.path.join(self.head, ".botvaerk/checks/x.py"),
              PROJ % (f"open({self.sentinel!r}, 'w').close()", "PASS", "()"))
        self.fx = fixture_file(d, pr("claude/feat-1-x", "no closing keyword"))

    def run_cli(self, *extra):
        return cli3("run", "--event", "pr", "--fixture", self.fx, "--format", "json", *extra)

    def test_head_cannot_change_verdict(self):
        rc, out, err = self.run_cli("--trusted-root", self.trusted, "--data-root", self.head)
        self.assertEqual(rc, 1, err)
        st = {r["check_id"]: r["status"] for r in json.loads(out)}
        self.assertEqual(st["build.pr-closes"], "FAIL")
        self.assertEqual(st["project.x"], "FAIL")
        self.assertFalse(os.path.exists(self.sentinel))

    def test_pr_requires_trusted_root(self):
        rc, out, err = self.run_cli()
        self.assertEqual(rc, 2)
        self.assertIn("error: --event pr requires --trusted-root", err)
        self.assertNotIn("Traceback", err)

    def test_trusted_without_config_uses_defaults(self):
        empty = os.path.join(self.d, "empty")
        os.makedirs(empty)
        rc, out, err = self.run_cli("--trusted-root", empty, "--data-root", self.head)
        self.assertEqual(rc, 1, err)
        self.assertFalse(os.path.exists(self.sentinel))

    def test_bad_trusted_config_is_clean_error(self):
        write(os.path.join(self.trusted, ".botvaerk/config.json"), json.dumps({"bogus": 1}))
        rc, out, err = self.run_cli("--trusted-root", self.trusted)
        self.assertEqual(rc, 2)
        self.assertIn("error:", err)
        self.assertNotIn("Traceback", err)

    def test_git_guard_keys_accepted(self):
        from botvaerk_checks.config import Config
        Config({"owner": "o", "allowed_types": [], "branch_prefix": "claude/", "protected_branches": ["main"]})


if __name__ == "__main__":
    unittest.main()
