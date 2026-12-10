import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_no_pull_request_target import NoPullRequestTarget
from botvaerk_checks.context.fixture import FixtureContext

W = ".github/workflows/"


def run(files, config=None):
    return NoPullRequestTarget().run(FixtureContext({"tree": list(files), "files": files, "config": config}))


class NoPullRequestTargetTest(unittest.TestCase):
    def test_pass_on_pull_request_and_push(self):
        self.assertEqual(run({W + "a.yml": "on:\n  pull_request:\n  push:\n"}).status, Status.PASS)

    def test_warn_names_the_file_and_the_reason(self):
        r = run({W + "a.yml": "on:\n  pull_request_target:\n    types: [labeled]\n", W + "b.yml": "on: push\n"})
        self.assertEqual(r.status, Status.WARN)
        self.assertEqual(len(r.findings), 1)
        self.assertIn("a.yml", r.findings[0])
        self.assertIn("2026-12-02", r.findings[0])

    def test_inline_list_and_yaml_extension(self):
        self.assertEqual(run({W + "a.yaml": "on:\n  - pull_request_target:\n"}).status, Status.WARN)

    def test_comments_and_prose_do_not_count(self):
        text = "# pull_request_target: blocked, so we use workflow_run\non:\n  workflow_run:  # not pull_request_target: here\n"
        self.assertEqual(run({W + "a.yml": text}).status, Status.PASS)

    def test_allow_param(self):
        cfg = {"params": {"build.no-pull-request-target": {"allow": ["a.yml"]}}}
        self.assertEqual(run({W + "a.yml": "on:\n  pull_request_target:\n"}, cfg).status, Status.PASS)

    def test_skip_without_workflows(self):
        self.assertEqual(run({"README.md": "x"}).status, Status.SKIP)


if __name__ == "__main__":
    unittest.main()
