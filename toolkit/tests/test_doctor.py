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
        "not_used": {"skill:devsecops": "no deployment yet", "inventory:coverage": "inventory not published yet"},
    }
    d.update(over)
    return json.dumps(d)


EMPTY_INV = os.path.join(tempfile.mkdtemp(), "inv.json")
with open(EMPTY_INV, "w") as _f:
    json.dump({"steps": []}, _f)


def by_id(results):
    return {r.check_id: r for r in results}


class DoctorTest(unittest.TestCase):
    def test_valid_project_passes(self):
        res = doctor.diagnose(MemoryRoot(FILES, status_checks=["doctor"]), manifest(), inventory=EMPTY_INV)
        self.assertFalse([r for r in res if r.status is Status.FAIL], res)
        self.assertEqual(by_id(res)["not-used.skill:devsecops"].status, Status.PASS)
        self.assertIn("no deployment yet", by_id(res)["not-used.skill:devsecops"].evidence)

    def test_unreadable_status_checks_skips_with_reason(self):
        res = by_id(doctor.diagnose(MemoryRoot(FILES), manifest(), inventory=EMPTY_INV))
        r = res["part.required-status-check:doctor"]
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings)

    def test_inventory_absent_fails(self):
        r = by_id(doctor.diagnose(MemoryRoot(FILES), manifest(not_used={}), inventory="/nonexistent"))["doctor.inventory"]
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("inventory.json missing from the toolkit", r.findings[0])

    def test_inventory_absent_with_declared_reason_is_visible_skip(self):
        m = manifest(not_used={"inventory:coverage": "inventory not published yet"})
        res = by_id(doctor.diagnose(MemoryRoot(FILES), m, inventory="/nonexistent"))
        self.assertEqual(res["doctor.inventory"].status, Status.SKIP)
        self.assertIn("inventory not published yet", res["doctor.inventory"].findings[0])
        # a blank reason is rejected by the manifest schema, never a silent pass
        with self.assertRaises(mf.ManifestError):
            doctor.diagnose(MemoryRoot(FILES), manifest(not_used={"inventory:coverage": " "}), inventory="/nonexistent")

    def test_unique_report_ids(self):
        m = json.loads(manifest())
        m["parts"] = [{"kind": "file", "path": "docs/a.md"}, {"kind": "file", "path": "docs/a.md"}]
        ids = [r.check_id for r in doctor.diagnose(MemoryRoot(FILES), json.dumps(m), inventory=EMPTY_INV)]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn("part.file:docs/a.md#2", ids)

    def test_modes_split_token_parts_from_project_code(self):
        root = MemoryRoot(FILES, status_checks=["doctor"])
        skip = by_id(doctor.diagnose(root, manifest(), inventory=EMPTY_INV, mode="skip-token"))
        self.assertEqual(skip["part.required-status-check:doctor"].status, Status.SKIP)
        self.assertIn("part.check-module:.botvaerk/checks/ok.py", skip)
        only = by_id(doctor.diagnose(root, manifest(), inventory=EMPTY_INV, mode="token-only"))
        self.assertEqual(set(only), {"part.required-status-check:doctor"})
        self.assertEqual(only["part.required-status-check:doctor"].status, Status.PASS)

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
        res = by_id(doctor.diagnose(MemoryRoot(FILES), json.dumps(broken), inventory=EMPTY_INV))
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
            self.assertEqual(run("--root", d, "--skip-status-checks", "--only-status-checks")[0], 2)
            self.assertEqual(run("--root", d, "--manifest", "/nonexistent.json")[0], 2)


if __name__ == "__main__":
    unittest.main()


class DoctorCliSplitAndLinksTest(unittest.TestCase):
    def run_cli(self, *a):
        import contextlib, io
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = doctor.main(list(a))
        return rc, out.getvalue(), err.getvalue()

    def project(self, d, text=None, files=None):
        os.makedirs(os.path.join(d, ".botvaerk", "checks"))
        with open(os.path.join(d, ".botvaerk", "manifest.json"), "w") as f:
            f.write(text or manifest(parts=[]))
        for name, body in (files or {}).items():
            with open(os.path.join(d, ".botvaerk", "checks", name), "w") as f:
                f.write(body)

    def test_token_only_runs_no_project_code(self):
        marker_src = "import os\nos.environ['X']='1'\nopen(os.path.join(os.path.dirname(__file__), 'ran'), 'w').close()\nCHECKS = []\n"
        with tempfile.TemporaryDirectory() as d:
            self.project(d, files={"boom.py": marker_src})
            rc, out, _ = self.run_cli("--root", d, "--only-status-checks")
            self.assertEqual(rc, 0, out)
            self.assertFalse(os.path.exists(os.path.join(d, ".botvaerk", "checks", "ran")))

    def test_manifest_symlink_outside_root_is_refused(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as outside:
            self.project(d)
            real = os.path.join(outside, "m.json")
            with open(real, "w") as f:
                f.write(manifest(parts=[]))
            link = os.path.join(d, ".botvaerk", "manifest.json")
            os.remove(link)
            os.symlink(real, link)
            rc, _, err = self.run_cli("--root", d)
            self.assertEqual(rc, 2)
            self.assertIn("resolves outside the project root", err)

    def test_config_symlink_outside_root_is_refused(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as outside:
            self.project(d)
            with open(os.path.join(outside, "c.json"), "w") as f:
                f.write("{}")
            os.symlink(os.path.join(outside, "c.json"), os.path.join(d, ".botvaerk", "config.json"))
            rc, _, err = self.run_cli("--root", d)
            self.assertEqual((rc, "resolves outside" in err), (2, True))

    def test_check_folder_symlink_outside_root_is_refused(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as outside:
            self.project(d)
            os.rmdir(os.path.join(d, ".botvaerk", "checks"))
            os.symlink(outside, os.path.join(d, ".botvaerk", "checks"))
            rc, _, err = self.run_cli("--root", d)
            self.assertEqual((rc, "resolves outside" in err), (2, True))

    def test_check_file_symlink_outside_root_is_refused(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as outside:
            self.project(d)
            with open(os.path.join(outside, "x.py"), "w") as f:
                f.write("CHECKS = []\n")
            os.symlink(os.path.join(outside, "x.py"), os.path.join(d, ".botvaerk", "checks", "x.py"))
            rc, _, err = self.run_cli("--root", d)
            self.assertEqual((rc, "resolves outside" in err), (2, True))

    def test_profile_symlink_outside_root_is_refused(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as outside:
            self.project(d)
            with open(os.path.join(outside, "p.md"), "w") as f:
                f.write("## A\ntext\n")
            os.symlink(os.path.join(outside, "p.md"), os.path.join(d, ".botvaerk", "profile.md"))
            rc, _, err = self.run_cli("--root", d)
            self.assertEqual((rc, "resolves outside" in err), (2, True))

    def test_symlink_inside_root_is_fine(self):
        with tempfile.TemporaryDirectory() as d:
            self.project(d)
            os.rename(os.path.join(d, ".botvaerk", "manifest.json"), os.path.join(d, "real.json"))
            os.symlink(os.path.join(d, "real.json"), os.path.join(d, ".botvaerk", "manifest.json"))
            self.assertEqual(self.run_cli("--root", d)[0], 0)

    def test_project_exit_zero_at_import_never_passes_cli(self):
        for src in ("raise SystemExit(0)", "import os\nos._exit(0)"):
            with self.subTest(src), tempfile.TemporaryDirectory() as d:
                self.project(d, files={"x.py": src + "\n"})
                self.assertEqual(self.run_cli("--root", d)[0], 2)
