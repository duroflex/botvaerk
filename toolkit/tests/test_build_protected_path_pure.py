import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_protected_path_pure import ProtectedPathPure
from botvaerk_checks.context.fixture import FixtureContext
from botvaerk_checks.lib.codeowners import LOCATIONS

from .helpers import cli3, fixture_file, pr


def run(files, config=None):
    data = pr("claude/chore-1-ci")
    data["changed_files"] = files
    if config:
        data["config"] = config
    return ProtectedPathPure().run(FixtureContext(data))


class ProtectedPathPureTest(unittest.TestCase):
    def test_only_protected_passes(self):
        r = run([".github/workflows/a.yml", "toolkit/x.py"])
        self.assertEqual(r.status, Status.PASS)
        self.assertIn("2 protected", r.evidence)

    def test_no_protected_passes(self):
        self.assertEqual(run(["src/a.py"]).status, Status.PASS)
        self.assertEqual(run([]).status, Status.PASS)

    def test_mixed_warns_and_lists_files(self):
        r = run([".github/workflows/a.yml", "src/a.py"])
        self.assertEqual(r.status, Status.WARN)
        self.assertIn("src/a.py", r.findings[0])

    def test_many_other_files_truncated(self):
        r = run([".botvaerk/config.json"] + [f"src/{i}.py" for i in range(15)])
        self.assertEqual(r.status, Status.WARN)
        self.assertIn("5 more", r.findings[0])

    def test_custom_globs(self):
        c = {"params": {"build.protected-path-pure": {"protected_paths": ["ci/*"]}}}
        self.assertEqual(run(["ci/a.yml", "src/a.py"], c).status, Status.WARN)
        self.assertEqual(run([".github/workflows/a.yml", "src/a.py"], c).status, Status.PASS)

    def test_warn_does_not_fail_exit_code(self):
        import tempfile
        d = tempfile.mkdtemp()
        data = pr("claude/chore-1-ci")
        data["changed_files"] = [".github/workflows/a.yml", "src/a.py"]
        fx = fixture_file(d, data)
        rc, out, err = cli3("run", "--event", "local", "--fixture", fx, "--only", "build.protected-path-pure")
        self.assertEqual(rc, 0, err)
        self.assertIn("WARN", out)
        self.assertIn("1 warnings", out)


class MergeBotParityTest(unittest.TestCase):
    def test_defaults_cover_merge_bot_paths(self):
        for f in [".github/actions/x/action.yml", *LOCATIONS]:
            self.assertEqual(run([f, "src/a.py"]).status, Status.WARN, f)

    def test_string_param_is_rejected(self):
        c = {"params": {"build.protected-path-pure": {"protected_paths": "toolkit/*"}}}
        self.assertEqual(run(["toolkit/a", "src/b"], c).status, Status.FAIL)
