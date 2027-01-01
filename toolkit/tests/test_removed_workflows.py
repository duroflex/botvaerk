"""A deleted workflow and the old name of a renamed one are not read (#542); a file that is there must still be readable."""
import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_actions_pinned import ActionsPinned
from botvaerk_checks.checks.build_pin_on_main import PinOnMain
from botvaerk_checks.checks.build_pipefail import Pipefail
from botvaerk_checks.checks.build_workflow_permissions import WorkflowPermissions
from botvaerk_checks.context.fixture import FixtureContext

W = ".github/workflows/"
OLD, NEW, GONE = W + "reusable-old.yml", W + "reusable-new.yml", W + "gone.yml"
CHECKS = (ActionsPinned, PinOnMain, Pipefail, WorkflowPermissions)
REUSABLE = "on: workflow_call\njobs:\n  a:\n    permissions:\n      contents: read\n    uses: ./" + W + "leaf.yml\n"
LEAF = "on: workflow_call\njobs:\n  b:\n    permissions:\n      contents: write\n    steps:\n      - run: echo\n"


class Recording(FixtureContext):
    """A context as the GitHub one: statuses for the PR's files, and both names of a rename in changed_files."""

    def __init__(self, changes, files, **kw):
        names = [n for c in changes for n in (c["filename"], c.get("previous_filename")) if n]
        super().__init__({"changed_files": names, "pr_file_changes": changes, "files": files, "pr": {"body": ""},
                          "tree": sorted(files), **kw})
        self.asked = []

    def read(self, path):
        self.asked.append(path)
        return super().read(path)


def changes():
    return [{"filename": GONE, "status": "removed"},
            {"filename": NEW, "status": "renamed", "previous_filename": OLD}]


class RemovedWorkflows(unittest.TestCase):
    def test_no_check_reads_a_name_that_is_gone(self):
        for check in CHECKS:
            ctx = Recording(changes(), {NEW: REUSABLE, W + "leaf.yml": LEAF})
            result = check().run(ctx)
            self.assertFalse({GONE, OLD} & set(ctx.asked), check.id)
            self.assertFalse([f for f in result.findings if "cannot be read" in f], (check.id, result.findings))

    def test_the_new_name_of_a_renamed_reusable_is_judged(self):
        result = WorkflowPermissions().run(Recording(changes(), {NEW: REUSABLE, W + "leaf.yml": LEAF}))
        self.assertEqual(result.status, Status.FAIL)
        self.assertIn(NEW, result.findings[0])
        self.assertIn("contents: write", result.findings[0])

    def test_only_deletions_is_a_skip(self):
        for check in CHECKS:
            result = check().run(Recording(changes()[:1], {}))
            self.assertEqual(result.status, Status.SKIP, check.id)

    def test_a_file_that_is_there_but_cannot_be_read_still_fails(self):
        for check in (ActionsPinned, WorkflowPermissions):
            result = check().run(Recording([{"filename": NEW, "status": "modified"}], {}))
            self.assertEqual(result.status, Status.FAIL, check.id)

    def test_a_path_called_removed_but_still_in_the_head_tree_is_judged(self):
        ctx = Recording(changes()[:1], {GONE: "steps:\n  - uses: actions/checkout@v4\n"})
        self.assertEqual(ActionsPinned().run(ctx).status, Status.FAIL)

    def test_a_local_run_without_statuses(self):
        """A deleted file is not in the tree; one that is in the tree and unreadable fails."""
        deleted = FixtureContext({"changed_files": [GONE], "files": {}, "tree": ["README.md"]})
        self.assertEqual(ActionsPinned().run(deleted).status, Status.SKIP)
        unreadable = FixtureContext({"changed_files": [NEW], "files": {}, "tree": [NEW]})
        self.assertEqual(ActionsPinned().run(unreadable).status, Status.FAIL)


if __name__ == "__main__":
    unittest.main()
