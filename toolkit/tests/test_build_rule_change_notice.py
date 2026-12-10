import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_rule_change_notice import RuleChangeNotice
from botvaerk_checks.context.fixture import FixtureContext


def run(files):
    return RuleChangeNotice().run(FixtureContext({"changed_files": files}))


class RuleChangeNoticeTest(unittest.TestCase):
    def test_pass_no_rule_files(self):
        r = run(["README.md", "src/a.py"])
        self.assertEqual(r.status, Status.PASS)
        self.assertEqual(r.evidence, "no rule files changed")
        self.assertEqual(r.findings, ())

    def test_pass_with_rule_files_listed(self):
        r = run([".botvaerk/config.json", ".botvaerk/manifest.json", ".botvaerk/profile.md",
                 ".botvaerk/checks/x.py", "toolkit/botvaerk_checks/runner.py", "README.md"])
        self.assertEqual(r.status, Status.PASS)
        self.assertEqual(r.findings, ())
        for p in (".botvaerk/config.json", ".botvaerk/manifest.json", ".botvaerk/profile.md",
                  ".botvaerk/checks/x.py", "toolkit/botvaerk_checks/runner.py"):
            self.assertIn(p, r.evidence)
        self.assertNotIn("README.md", r.evidence)

    def test_dict_entries_and_empty(self):
        r = run([{"filename": ".botvaerk/config.json"}])
        self.assertIn(".botvaerk/config.json", r.evidence)
        self.assertEqual(run([]).evidence, "no rule files changed")


if __name__ == "__main__":
    unittest.main()
