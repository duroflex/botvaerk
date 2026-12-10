"""Tests of botvaerk_rc.rc_plan (no network)."""
import contextlib
import io
import json
import os
import tempfile
import unittest

from botvaerk_rc import rc_plan

from .fake_gh import ApiError, FakeApi

SHA = "d" * 40


def api(answer=None):
    return FakeApi().on("GET", "repos/o/r/git/ref/heads/rc/2026-12-10", answer or {"object": {"sha": SHA}})


class PlanTest(unittest.TestCase):
    def test_ok_pins_the_sha_and_normalises_parts(self):
        out = rc_plan.plan(api(), "rc/2026-12-10", '[{"name": "t", "required": true, "command": "echo hi"}]')
        self.assertEqual((out["ref"], out["sha"], out["has_parts"]), ("rc/2026-12-10", SHA, "true"))
        self.assertEqual(json.loads(out["parts"])[0], {"name": "t", "label": "t", "required": True, "asset_glob": "", "if_exists": "", "command": "echo hi"})
        self.assertNotIn("\n", out["parts"])

    def test_no_parts(self):
        self.assertEqual(rc_plan.plan(api(), "rc/2026-12-10", "[]")["has_parts"], "false")

    def test_bad_ref_or_parts_refused_before_any_api_call(self):
        for ref in ("main", "rc/2026-02-30", "rc/2026-12-10\n", "rc/2026-12-10/../x", "claude/x", ""):
            a = api()
            with self.assertRaises(ValueError, msg=ref):
                rc_plan.plan(a, ref, "[]")
            self.assertEqual(a.calls, [])
        with self.assertRaises(ValueError):
            rc_plan.plan(api(), "rc/2026-12-10", '[{"name": "x;rm -rf"}]')
        with self.assertRaises(ValueError):   # a part without a command is refused here, before the matrix starts
            rc_plan.plan(api(), "rc/2026-12-10", '[{"name": "t", "required": true}]')

    def test_unresolvable_or_odd_answers_fail(self):
        for ans in (ApiError(404, "no"), {"object": {}}, {"object": {"sha": "xyz"}}, {"x": 1}, {"object": {"sha": SHA + "0"}}):
            with self.assertRaises(ApiError, msg=ans):
                rc_plan.plan(api(ans), "rc/2026-12-10", "[]")


class MainTest(unittest.TestCase):
    def test_writes_github_output(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "out")
            with contextlib.redirect_stdout(io.StringIO()), mock_env(GITHUB_OUTPUT=out):
                self.assertEqual(rc_plan.main(["--ref", "rc/2026-12-10"], api=api()), 0)
            with open(out) as f:
                text = f.read()
            self.assertIn(f"sha={SHA}\n", text)
            self.assertIn("has_parts=false\n", text)

    def test_failure_exits_1(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(rc_plan.main(["--ref", "main"], api=api()), 1)


@contextlib.contextmanager
def mock_env(**kw):
    old = {k: os.environ.get(k) for k in kw}
    os.environ.update(kw)
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
