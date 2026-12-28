import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_area_claim import AreaClaim
from botvaerk_checks.context.fixture import FixtureContext

OWNERS = """# area: docs (shared)
/docs/ @own
# area: code
/src/ @own
# area: web
/web/ @own
"""


def run(changed, claim="code", owners=OWNERS, **data):
    files = {"CODEOWNERS": owners} if owners is not None else {}
    return AreaClaim().run(FixtureContext({"changed_files": changed, "area_claim": claim, "files": files, **data}))


class AreaClaimTest(unittest.TestCase):
    def test_pass_claimed_shared_and_unowned(self):
        self.assertEqual(run(["src/a.py", "docs/a.md", "other.txt"]).status, Status.PASS)

    def test_fail_lists_file_and_area(self):
        r = run(["src/a.py", "web/b.js"])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("web/b.js -> web", r.findings[0])
        self.assertNotIn("src/a.py", r.findings[0])
        self.assertIn("areas claim <area>", r.findings[0])

    def test_fail_shows_at_most_20(self):
        r = run([f"web/{i:02}" for i in range(23)])
        self.assertIn("web/19 -> web and 3 more", r.findings[0])
        self.assertNotIn("web/20", r.findings[0])

    def test_skip_without_claim(self):
        r = run(["web/b.js"], claim=None)
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])

    def test_skip_without_codeowners_at_the_base(self):
        self.assertEqual(run(["web/b.js"], owners=None).status, Status.SKIP)
        self.assertEqual(run(["web/b.js"], trusted_files={}).status, Status.SKIP)

    def test_areas_come_from_the_trusted_base(self):
        r = run(["web/b.js"], owners="# area: code\n/web/ @own\n", trusted_files={"CODEOWNERS": OWNERS})
        self.assertEqual(r.status, Status.FAIL)

    def test_local_event_only(self):
        self.assertEqual(AreaClaim.events, {"local"})
