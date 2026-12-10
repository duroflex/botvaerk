import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.deliver_release_note import ReleaseNote
from botvaerk_checks.context.fixture import FixtureContext


def run(**d):
    return ReleaseNote().run(FixtureContext(d))


def comment(body):
    return {"comments": [{"user": "bot", "body": body, "created_at": "2026-12-01T10:00:00Z", "url": "u"}]}


class ReleaseNoteTest(unittest.TestCase):
    def test_pass_file(self):
        self.assertEqual(run(files={"RELEASE_NOTES.md": "New export.\nRollback step: revert the PR"}).status, Status.PASS)

    def test_pass_comment_section(self):
        self.assertEqual(run(**comment("### Release note (#7)\nWhat changed: x\nRollback step: revert\n")).status, Status.PASS)

    def test_pass_param_path(self):
        cfg = {"params": {"deliver.release-note": {"release_note_path": "N.md"}}}
        self.assertEqual(run(config=cfg, files={"N.md": "x\nRollback: revert"}).status, Status.PASS)

    def test_fail_no_rollback(self):
        r = run(files={"RELEASE_NOTES.md": "New export."})
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("Rollback", r.findings[0])

    def test_fail_empty(self):
        self.assertEqual(run(files={"RELEASE_NOTES.md": "  \n"}).status, Status.FAIL)

    def test_skip_none(self):
        r = run()
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])


class ReleaseNoteQaTest(unittest.TestCase):
    def test_fail_missing_with_pr(self):
        self.assertEqual(run(pr={"head_ref": "x", "body": "nothing"}).status, Status.FAIL)

    def test_fail_negated_rollback(self):
        for step in ("not possible", "none", "N/A", "cannot be undone"):
            self.assertEqual(run(files={"RELEASE_NOTES.md": f"v1 new\nRollback: {step}"}).status, Status.FAIL, step)

    def test_version_checked(self):
        cfg = {"params": {"deliver.release-note": {"version": "1.4.0"}}}
        self.assertEqual(run(config=cfg, files={"RELEASE_NOTES.md": "v1.3 new\nRollback: revert"}).status, Status.FAIL)
        self.assertEqual(run(config=cfg, files={"RELEASE_NOTES.md": "v1.4.0 new\nRollback: revert"}).status, Status.PASS)
