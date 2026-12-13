import subprocess
import unittest
from types import SimpleNamespace

from botvaerk_gate.gh_rest import ApiError, GhApi


def runner(rc=0, out="{}", err="", exc=None, seen=None):
    def run(cmd, **kw):
        if seen is not None:
            seen.update(kw)
        if exc:
            raise exc
        return SimpleNamespace(returncode=rc, stdout=out, stderr=err)
    return run


class ApiErrorTest(unittest.TestCase):
    def test_message_without_where(self):
        e = ApiError(404, "nope")
        self.assertEqual(str(e), "HTTP 404: nope")
        self.assertEqual(e.where, "")
        self.assertEqual(e.status, 404)

    def test_message_with_where(self):
        e = ApiError(500, "boom", "GET repos/o/r")
        self.assertEqual(str(e), "GET repos/o/r: HTTP 500: boom")
        self.assertEqual(e.where, "GET repos/o/r")


class GhApiTest(unittest.TestCase):
    def test_default_timeout_and_override(self):
        self.assertEqual(GhApi("o/r").timeout, 120)
        seen = {}
        GhApi("o/r", run=runner(seen=seen), timeout=7).get("x")
        self.assertEqual(seen["timeout"], 7)

    def test_where_on_every_error(self):
        cases = [
            runner(rc=1, err="gh: Not Found (HTTP 404)"),
            runner(exc=subprocess.TimeoutExpired("gh", 1)),
            runner(out="not json"),
        ]
        for run in cases:
            with self.assertRaises(ApiError) as cm:
                GhApi("o/r", run=run).request("POST", "repos/{repo}/issues")
            self.assertEqual(cm.exception.where, "POST repos/o/r/issues")
            self.assertTrue(str(cm.exception).startswith("POST repos/o/r/issues: HTTP "))
        with self.assertRaises(ApiError) as cm:
            GhApi("o/r", run=runner(rc=1, err="HTTP 404")).get("repos/o/r")
        self.assertEqual(cm.exception.status, 404)


if __name__ == "__main__":
    unittest.main()
