import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from botvaerk_checks import doctor, pin_age
from botvaerk_checks import root as root_mod
from botvaerk_checks.api import Status
from botvaerk_checks.root import FsRoot, MemoryRoot, SplitRoot

OLD, NEW, OTHER = "a" * 40, "b" * 40, "c" * 40
CALL = "duroflex/botvaerk/.github/workflows/reusable-toolkit-pr.yml"


def workflow(sha):
    return f"jobs:\n  x:\n    uses: {CALL}@{sha}\n    with:\n      toolkit_ref: {sha}\n"


class ApiRoot(MemoryRoot):
    repo = "o/r"

    def __init__(self, files, behind=3, status="ahead", error=None):
        super().__init__(files)
        self.calls, self.behind, self.status, self.error = [], behind, status, error

    def api(self, path):
        self.calls.append(path)
        if self.error and self.error in path:
            raise RuntimeError("gh: HTTP 500")
        if path.endswith("commits/main"):
            return {"sha": NEW}
        return {"status": self.status, "ahead_by": self.behind}


def project(sha=OLD, keep=None, **kw):
    files = {".github/workflows/a.yml": workflow(sha)}
    if keep is not None:
        files[".botvaerk/config.json"] = json.dumps({"params": {"doctor.pin-age": {"keep": keep}}})
    return ApiRoot(files, **kw)


class PinAgeTest(unittest.TestCase):
    def test_behind_warns_with_count_and_newest_sha(self):
        r = pin_age.check(project())
        self.assertEqual(r.status, Status.WARN)
        self.assertEqual(len(r.findings), 1)
        for part in (OLD, NEW, "3 commit(s) behind", ".github/workflows/a.yml"):
            self.assertIn(part, r.findings[0])

    def test_up_to_date_passes(self):
        r = pin_age.check(project(NEW))
        self.assertEqual((r.status, r.findings), (Status.PASS, ()))

    def test_each_pin_is_reported(self):
        root = ApiRoot({".github/workflows/a.yml": workflow(OLD), ".github/workflows/b.yaml": workflow(OTHER)})
        self.assertEqual(len(pin_age.check(root).findings), 2)

    def test_pin_off_main_warns(self):
        r = pin_age.check(project(status="diverged"))
        self.assertIn("not on main", r.findings[0])

    def test_finds_flow_style_and_checkout_ref_and_skips_the_rest(self):
        text = (f"jobs:\n  f: {{uses: {CALL}@{OLD}}}\n  c:\n    steps:\n      - uses: actions/checkout@{NEW}\n        with:\n"
                f"          repository: duroflex/botvaerk\n          path: bv\n          ref: {OTHER}\n"
                f"#     uses: {CALL}@{'d' * 40}\n  t:\n    uses: {CALL}@main\n")
        self.assertEqual(sorted(pin_age.find_pins(MemoryRoot({".github/workflows/a.yml": text}))), [OLD, OTHER])

    def test_no_pins_no_result(self):
        self.assertIsNone(pin_age.check(ApiRoot({".github/workflows/a.yml": "jobs: {}\n"})))

    def test_declared_pin_is_not_reported(self):
        root = project(keep={OLD: "waiting for the fix"})
        r = pin_age.check(root)
        self.assertEqual((r.status, root.calls), (Status.PASS, []))
        self.assertIn("waiting for the fix", r.evidence)

    def test_declaration_covers_only_that_sha_and_needs_a_reason(self):
        self.assertEqual(pin_age.check(project(keep={OTHER: "old hold"})).status, Status.WARN)
        r = pin_age.check(project(keep={OLD: " "}))
        self.assertIn("is ignored", r.findings[0])
        self.assertIn("behind main", r.findings[1])
        self.assertIn("must be an object", pin_age.check(project(keep=[OLD])).findings[0])

    def test_api_error_is_an_error_not_up_to_date(self):
        for failing in ("commits/main", "compare/"):
            r = pin_age.check(project(error=failing))
            self.assertEqual(r.status, Status.WARN, failing)
            self.assertIn("ERROR", r.findings[0])
            self.assertNotIn("up to date", r.evidence)

    def test_malformed_answer_is_an_error(self):
        r = pin_age.check(project(status="surprise"))
        self.assertIn("ERROR", r.findings[0])

    def test_calls_are_bounded_and_the_rest_is_reported(self):
        root = ApiRoot({f".github/workflows/{i}.yml": workflow(str(i) * 40) for i in range(7)})
        r = pin_age.check(root)
        self.assertEqual(len(root.calls), 1 + pin_age.MAX_PINS)
        self.assertIn("only 5 were compared", r.findings[0])


class DoctorPinAgeTest(unittest.TestCase):
    """AC2: the doctor run warns and still exits 0, also when the API fails."""

    def run_doctor(self, gh, *args):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, ".botvaerk"))
            os.makedirs(os.path.join(d, ".github", "workflows"))
            with open(os.path.join(d, ".github", "workflows", "a.yml"), "w") as f:
                f.write(workflow(OLD))
            with open(os.path.join(d, ".botvaerk", "manifest.json"), "w") as f:
                json.dump({"schema": "botvaerk-manifest/1", "owner": "dad", "parts": [],
                           "stages": {s: {"used": True} for s in ("new", "ready", "build", "validate", "deliver", "operate")}}, f)
            out = io.StringIO()
            make = lambda directory, repo=None: FsRoot(directory, repo=repo, gh=gh)
            with mock.patch.object(doctor, "FsRoot", make), contextlib.redirect_stdout(out), \
                    mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": ""}):
                code = doctor.main(["--root", d, *args])
            return code, out.getvalue()

    def test_status_step_warns_and_passes(self):
        def gh(a):
            return {"sha": NEW} if a[0].endswith("commits/main") else {"status": "ahead", "ahead_by": 2}
        code, out = self.run_doctor(gh, "--repo", "o/r", "--only-status-checks")
        self.assertEqual(code, 0, out)
        self.assertIn("2 commit(s) behind", out)
        self.assertRegex(out, r"(?m)^1 checks, 0 failed, 1 warnings$")

    def test_api_failure_does_not_block(self):
        def gh(a):
            raise OSError("gh not installed")
        code, out = self.run_doctor(gh, "--repo", "o/r", "--only-status-checks")
        self.assertEqual(code, 0, out)
        self.assertIn("ERROR", out)

    def test_no_api_without_repo_or_in_the_tokenless_step(self):
        def gh(a):
            raise AssertionError("API called")
        for args in ((), ("--repo", "o/r", "--skip-status-checks")):
            self.assertNotIn(pin_age.CHECK_ID, self.run_doctor(gh, *args)[1])

    def test_split_root_uses_the_trusted_api_and_the_head_pins(self):
        trusted = ApiRoot({})
        r = pin_age.check(SplitRoot(trusted, MemoryRoot({".github/workflows/a.yml": workflow(OLD)})))
        self.assertEqual(r.status, Status.WARN)


if __name__ == "__main__":
    unittest.main()
