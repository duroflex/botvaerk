"""Tests for wait_for_checks.py. Run: python3 -m unittest discover -s scripts"""
import io
import os
import sys
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wait_for_checks as w  # noqa: E402
from botvaerk_forge import ForgeError  # noqa: E402
from botvaerk_forge.fake import FakeForge  # noqa: E402


def run(name, status="completed", conclusion="success"):
    return {"name": name, "status": status, "conclusion": conclusion}


class Decide(unittest.TestCase):
    def test_green(self):
        self.assertEqual(w.decide([run("a"), run("b", conclusion="skipped")], [{"state": "success"}]), ("green", []))

    def test_pending_states(self):
        for st in ("queued", "in_progress", "waiting", "pending"):
            self.assertEqual(w.decide([run("a", st, None)], [])[0], "pending")
        self.assertEqual(w.decide([], [{"context": "x", "state": "pending"}])[0], "pending")

    def test_failed_names(self):
        v, names = w.decide([run("b", conclusion="failure"), run("a", conclusion="cancelled")], [])
        self.assertEqual((v, names), ("failed", ["a", "b"]))

    def test_failure_wins_over_pending(self):
        self.assertEqual(w.decide([run("a", conclusion="failure"), run("b", "queued", None)], [])[0], "failed")

    def test_failed_status(self):
        self.assertEqual(w.decide([], [{"context": "ci/x", "state": "failure"}]), ("failed", ["ci/x"]))


class Wait(unittest.TestCase):
    def go(self, answers):
        calls, naps = [], []
        seq = iter(answers)

        test = self

        class Forge(FakeForge):
            def commit_check_runs(self, ref):
                calls.append(ref)
                test.cur = next(seq)
                if isinstance(test.cur, Exception):
                    raise test.cur
                return test.cur

        t = [0]
        sleeps = lambda s: (naps.append(s), t.__setitem__(0, t[0] + s))
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = w.wait("o/r", "abc", 60, 150, Forge(), sleeps, lambda: t[0])
        return code, buf.getvalue(), calls, naps

    def test_waits_then_green(self):
        code, out, calls, naps = self.go([[run("a", "queued", None)], [run("a")]])
        self.assertEqual((code, out, naps), (0, "checks: all green\n", [60]))
        self.assertEqual(calls, ["abc", "abc"])

    def test_unreachable_host_is_not_a_verdict(self):
        code, out, _, _ = self.go([ForgeError(0, "down"), [run("a")]])
        self.assertEqual((code, out), (0, "checks: all green\n"))

    def test_failed(self):
        code, out, _, _ = self.go([[run("a", conclusion="failure")]])
        self.assertEqual((code, out), (1, "checks: failed: a\n"))

    def test_timeout(self):
        code, out, _, _ = self.go([[run("a", "queued", None)]] * 10)
        self.assertEqual((code, out), (2, "checks: timeout\n"))

    def test_no_checks_yet_is_not_green(self):
        code, out, _, _ = self.go([[], [run("a")]])
        self.assertEqual((code, out), (0, "checks: all green\n"))


if __name__ == "__main__":
    unittest.main()
