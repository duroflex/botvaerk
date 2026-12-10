import json
import os
import tempfile
import unittest

from botvaerk_checks import doctor
from botvaerk_checks import manifest as mf
from botvaerk_checks.api import Status
from botvaerk_checks.root import MemoryRoot

from .test_parts import FILES, SHA, USES


def manifest(**over):
    d = {
        "schema": "botvaerk-manifest/1", "owner": "dad",
        "stages": {**{s: {"used": True} for s in mf.STAGES}, "operate": {"used": False, "reason": "no prod yet"}},
        "parts": [
            {"kind": "file", "path": "docs/a.md"},
            {"kind": "profile-section", "title": "Filled"},
            {"kind": "skill", "name": "s", "path": ".claude/skills/s/SKILL.md"},
            {"kind": "check-module", "path": ".botvaerk/checks/ok.py"},
            {"kind": "workflow-pin", "path": ".github/workflows/a.yml", "uses": USES},
            {"kind": "test-job", "workflow": ".github/workflows/ci.yml", "job": "unit", "level": "unit"},
            {"kind": "required-status-check", "name": "doctor"},
        ],
        "not_used": {"skill:devsecops": "no deployment yet"},
    }
    d.update(over)
    return json.dumps(d)


def by_id(results):
    return {r.check_id: r for r in results}


class DoctorTest(unittest.TestCase):
    def test_valid_project_passes(self):
        res = doctor.diagnose(MemoryRoot(FILES, status_checks=["doctor"]), manifest())
        self.assertFalse([r for r in res if r.status is Status.FAIL], res)
        self.assertEqual(by_id(res)["not-used.skill:devsecops"].status, Status.PASS)
        self.assertIn("no deployment yet", by_id(res)["not-used.skill:devsecops"].evidence)

    def test_unreadable_status_checks_skips_with_reason(self):
        res = by_id(doctor.diagnose(MemoryRoot(FILES), manifest()))
        r = res["part.required-status-check:doctor"]
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings)

    def test_inventory_absent_is_skip(self):
        r = by_id(doctor.diagnose(MemoryRoot(FILES), manifest(), inventory="/nonexistent"))["doctor.inventory"]
        self.assertEqual(r.status, Status.SKIP)
        self.assertIn("not found", r.findings[0])

    def test_inventory_coverage_only_for_used_stages(self):
        inv = {"steps": [
            {"id": "s1", "stage": "build", "check": "build.x", "kind": "D"},
            {"id": "s2", "stage": "operate", "check": "operate.y", "kind": "D"},
            {"id": "s3", "stage": "build", "check": None, "kind": "J"},
            {"id": "s4", "stage": "any", "check": None, "kind": "D"},
        ]}
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "inv.json")
            with open(p, "w") as f:
                json.dump(inv, f)
            r = by_id(doctor.diagnose(MemoryRoot(FILES), manifest(), known_ids=[], inventory=p))["doctor.inventory"]
            self.assertEqual(r.status, Status.FAIL)
            self.assertEqual(len(r.findings), 2)  # s1 and s4; operate is not used, s3 is judgement
            ok = by_id(doctor.diagnose(MemoryRoot({**FILES, ".botvaerk/config.json": json.dumps({"waivers": {"s4": "x #1"}})}),
                                       manifest(), known_ids=["build.x"], inventory=p))["doctor.inventory"]
            self.assertEqual(ok.status, Status.PASS)

    def test_broken_project_fails_each_problem(self):
        broken = json.loads(manifest())
        broken["parts"] = [
            {"kind": "file", "path": "gone.md"},
            {"kind": "hologram", "name": "x"},
            {"kind": "skill", "name": "s"},
            {"kind": "workflow-pin", "path": ".github/workflows/a.yml", "uses": USES},
            {"kind": "workflow-pin", "path": ".github/workflows/b.yml", "uses": USES},
        ]
        broken["stages"].pop("new")
        res = by_id(doctor.diagnose(MemoryRoot(FILES), json.dumps(broken)))
        failed = {k for k, r in res.items() if r.status is Status.FAIL}
        self.assertEqual(failed, {"part.file:gone.md", "part.hologram:?", "part.skill:s",
                                  "part.workflow-pin:all", "doctor.stages"})
        self.assertIn("Unknown part kind 'hologram'", res["part.hologram:?"].findings[0])

    def test_owner_mismatch_fails(self):
        files = {**FILES, ".botvaerk/config.json": json.dumps({"owner": "someone"})}
        self.assertEqual(by_id(doctor.diagnose(MemoryRoot(files), manifest()))["doctor.config"].status, Status.FAIL)

    def test_new_kind_is_a_file_only(self):
        # a kind is just a module with KIND/FIELDS/validate; an unknown one fails, never passes silently
        r = doctor.check_part({"kind": "x"}, {}, MemoryRoot())
        self.assertEqual(r.status, Status.FAIL)


class DoctorCliTest(unittest.TestCase):
    def project(self, d, text):
        os.makedirs(os.path.join(d, ".botvaerk"))
        with open(os.path.join(d, ".botvaerk", "manifest.json"), "w") as f:
            f.write(text)

    def test_cli_pass_fail_and_errors(self):
        import contextlib, io
        def run(*a):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = doctor.main(list(a))
            return rc, out.getvalue(), err.getvalue()
        with tempfile.TemporaryDirectory() as d:
            self.project(d, manifest(parts=[]))
            rc, out, _ = run("--root", d, "--format", "json")
            self.assertEqual(rc, 0)
            self.assertIn("doctor.stages", [r["check_id"] for r in json.loads(out)])
            self.assertEqual(run("--root", d)[0], 0)
        with tempfile.TemporaryDirectory() as d:
            self.project(d, manifest(parts=[{"kind": "file", "path": "nope"}]))
            self.assertEqual(run("--root", d)[0], 1)
        with tempfile.TemporaryDirectory() as d:
            self.project(d, manifest(schema="botvaerk-manifest/2"))
            rc, _, err = run("--root", d)
            self.assertEqual(rc, 2)
            self.assertIn("needs a newer toolkit", err)
            self.assertEqual(run("--root", d, "--migrate")[0], 2)
            self.assertEqual(run("--root", d, "--nonsense")[0], 2)
            self.assertEqual(run("--root", d, "--manifest", "/nonexistent.json")[0], 2)


if __name__ == "__main__":
    unittest.main()
