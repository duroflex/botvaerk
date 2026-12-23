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
        return {"status": self.status, "ahead_by": self.behind, "behind_by": 99}


def project(sha=OLD, keep=None, **kw):
    files = {".github/workflows/a.yml": workflow(sha)}
    if keep is not None:
        files[".botvaerk/config.json"] = json.dumps({"params": {"doctor.pin-age": {"keep": keep}}})
    return ApiRoot(files, **kw)


class PinAgeTest(unittest.TestCase):
    def test_behind_warns_with_count_and_newest_sha(self):
        r = pin_age.check(project())
        self.assertEqual(r.status, Status.WARN)
        self.assertEqual(len(r.findings), 2)
        for part in (OLD, "3 commit(s) behind", "in a.yml"):
            self.assertIn(part, r.findings[0])
        self.assertIn(NEW, r.findings[1])

    def test_up_to_date_passes(self):
        r = pin_age.check(project(NEW))
        self.assertEqual((r.status, r.findings), (Status.PASS, ()))

    def test_each_pin_is_reported(self):
        root = ApiRoot({".github/workflows/a.yml": workflow(OLD), ".github/workflows/b.yaml": workflow(OTHER)})
        findings = pin_age.check(root).findings
        self.assertEqual(len(findings), 3)
        self.assertEqual(" ".join(findings).count(NEW), 1)  # newest SHA named once

    def test_pin_off_main_warns(self):
        for status in ("diverged", "behind"):
            r = pin_age.check(project(status=status))
            self.assertIn("not on main", r.findings[0], status)
            self.assertNotIn("ERROR", r.findings[0], status)

    def test_checkout_ref_anywhere_in_the_with_block(self):
        repo, ref = "repository: duroflex/botvaerk", f"ref: {OTHER}"
        step = "jobs:\n  c:\n    steps:\n      - uses: actions/checkout@v4\n"
        for block in (f"        with:\n          {ref}\n          {repo}\n",
                      f"        with:\n          {repo}\n\n          {ref}\n",
                      f"        with:\n          {repo}\n          sparse-checkout: |\n            a\n            b\n          {ref}\n",
                      f"        with:\n          {ref}\n          sparse-checkout: |\n            a\n          {repo}\n",
                      f"        with: {{repository: duroflex/botvaerk, ref: {OTHER}}}\n",
                      f"        with: {{ref: '{OTHER}', token: \"${{{{ secrets.T }}}}\", repository: 'duroflex/botvaerk'}}\n"):
            self.assertEqual(list(pin_age.find_pins(MemoryRoot({".github/workflows/a.yml": step + block}))), [OTHER], block)

    def test_ref_of_another_step_is_not_taken(self):
        text = (f"jobs:\n  c:\n    steps:\n      - uses: actions/checkout@v4\n        with:\n          ref: {OLD}\n"
                f"      - uses: actions/checkout@v4\n        with:\n          repository: duroflex/botvaerk\n"
                f"      - uses: actions/checkout@v4\n        with: {{ref: {NEW}}}\n")
        self.assertEqual(pin_age.find_pins(MemoryRoot({".github/workflows/a.yml": text})), {})

    def test_commented_out_pins_are_skipped(self):
        text = f"jobs:\n  x:\n    # uses: {CALL}@{OLD}\n    # was: {{uses: {CALL}@{OTHER}}}\n    uses: {CALL}@main\n"
        self.assertEqual(pin_age.find_pins(MemoryRoot({".github/workflows/a.yml": text})), {})

    def test_answer_without_a_sha_for_main_is_an_error(self):
        root = project()
        root.api = lambda path: {"sha": "main"}
        r = pin_age.check(root)
        self.assertEqual(r.status, Status.WARN)
        self.assertIn("ERROR", r.findings[0])

    def test_short_sha_under_keep_does_not_count(self):
        r = pin_age.check(project(keep={OLD[:12]: "hold"}))
        self.assertIn("is ignored", r.findings[0])
        self.assertIn("behind main", r.findings[1])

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

    def test_calls_are_bounded_most_used_first_and_the_rest_is_named(self):
        shas = [f"{i:040x}" for i in range(pin_age.MAX_PINS + 2)]
        files = {f".github/workflows/{i:02}.yml": workflow(s) for i, s in enumerate(shas)}
        files[".github/workflows/again.yml"] = workflow(shas[-1])  # the most used pin sorts last by SHA
        root = ApiRoot(files)
        r = pin_age.check(root)
        self.assertEqual(len(root.calls), 1 + pin_age.MAX_PINS)
        self.assertIn(shas[-1], root.calls[1])
        left_out = [f for f in r.findings if "were not compared" in f]
        self.assertEqual(len(left_out), 1)
        for sha in shas[-3:-1]:
            self.assertIn(sha, left_out[0])

    def test_total_time_is_bounded(self):
        root = ApiRoot({".github/workflows/a.yml": workflow(OLD), ".github/workflows/b.yml": workflow(OTHER)})
        with mock.patch.object(pin_age.time, "monotonic", side_effect=[0, 1, pin_age.MAX_SECONDS + 1]):
            r = pin_age.check(root)
        self.assertEqual(len(root.calls), 2)
        self.assertIn(f"1 of 2 pins were not compared", " ".join(r.findings))
        self.assertIn(OTHER, [f for f in r.findings if "not compared" in f][0])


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

    def test_full_run_with_repo_has_the_row(self):
        def gh(a):
            if a[0].endswith("commits/main"):
                return {"sha": NEW}
            if "/compare/" in a[0]:
                return {"status": "ahead", "ahead_by": 2}
            raise RuntimeError("not available")
        self.assertIn(pin_age.CHECK_ID, self.run_doctor(gh, "--repo", "o/r")[1])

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
        self.assertEqual(len(trusted.calls), 2)
        self.assertIn("behind main", r.findings[0])


if __name__ == "__main__":
    unittest.main()
