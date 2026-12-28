import json
import os
import tempfile
import unittest

from botvaerk_checks import doctor
from botvaerk_checks import manifest as mf
from botvaerk_checks.api import Status
from botvaerk_checks.lib.codeowners import LOCATIONS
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


def write_inventory(path, rows):
    os.makedirs(path, exist_ok=True)
    for r in rows:
        with open(os.path.join(path, r["id"] + ".json"), "w") as f:
            json.dump(r, f)


EMPTY_INV = os.path.join(tempfile.mkdtemp(), "inventory.d")
write_inventory(EMPTY_INV, [])


_REAL_INVENTORY = doctor.INVENTORY


def setUpModule():  # the CLI tests judge small fake projects; they must not need every step of the shipped inventory
    doctor.INVENTORY = EMPTY_INV


def tearDownModule():
    doctor.INVENTORY = _REAL_INVENTORY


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
        self.assertIn("inventory missing or unreadable", r.findings[0])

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
        rows = [
            {"id": "build.s1", "stage": "build", "check": "build.x", "kind": "D", "planned": False},
            {"id": "operate.s2", "stage": "operate", "check": "operate.y", "kind": "D", "planned": False},
            {"id": "build.s3", "stage": "build", "check": None, "kind": "J", "planned": False},
            {"id": "any.s4", "stage": "any", "check": None, "kind": "D", "planned": False},
            {"id": "build.s5", "stage": "build", "check": "build.z", "kind": "D", "planned": True},
        ]
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "inventory.d")
            write_inventory(p, rows)
            r = by_id(doctor.diagnose(MemoryRoot(FILES), manifest(), known_ids=[], inventory=p))["doctor.inventory"]
            self.assertEqual(r.status, Status.FAIL)
            self.assertEqual(len(r.findings), 2)  # s1 and s4; operate unused, s3 is judgement, s5 is planned
            ok = by_id(doctor.diagnose(MemoryRoot({**FILES, ".botvaerk/config.json": json.dumps({"waivers": {"any.s4": "x #1"}})}),
                                       manifest(), known_ids=["build.x"], inventory=p))["doctor.inventory"]
            self.assertEqual(ok.status, Status.PASS)

    def test_stale_inventory_switch_fails_when_inventory_loads(self):
        r = by_id(doctor.diagnose(MemoryRoot(FILES), manifest(not_used={"inventory:coverage": "x"}), inventory=EMPTY_INV))["doctor.inventory"]
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("stale not_used inventory:coverage: the toolkit now ships an inventory; remove the line", r.findings[0])

    def test_coverage_ids_come_from_the_child_not_from_this_process(self):
        rows = [{"id": "build.s1", "stage": "build", "check": "project.ok", "kind": "D", "planned": False}]
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "inventory.d")
            write_inventory(p, rows)
            r = by_id(doctor.diagnose(MemoryRoot(FILES), manifest(), inventory=p))["doctor.inventory"]
            self.assertEqual(r.status, Status.PASS, r.findings)

    def test_unloadable_inventory_fails_unless_declared(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "inventory.d")
            os.makedirs(p)
            with open(os.path.join(p, "bad.json"), "w") as f:
                f.write("{not json")
            r = by_id(doctor.diagnose(MemoryRoot(FILES), manifest(not_used={}), inventory=p))["doctor.inventory"]
            self.assertEqual(r.status, Status.FAIL)
            self.assertIn("inventory missing or unreadable", r.findings[0])
            declared = manifest(not_used={"inventory:coverage": "x"})
            r = by_id(doctor.diagnose(MemoryRoot(FILES), declared, inventory=p))["doctor.inventory"]
            self.assertEqual(r.status, Status.SKIP)

    def test_shipped_inventory_loads(self):
        r = by_id(doctor.diagnose(MemoryRoot(FILES), manifest(not_used={}), known_ids=[], inventory=_REAL_INVENTORY))["doctor.inventory"]
        self.assertNotIn("unreadable", " ".join(r.findings))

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

    def test_full_run_has_the_role_coverage_row(self):
        self.assertIn("doctor.role-coverage", by_id(doctor.diagnose(MemoryRoot(FILES), manifest(), inventory=EMPTY_INV)))

    def test_owner_mismatch_fails(self):
        files = {**FILES, ".botvaerk/config.json": json.dumps({"owner": "someone"})}
        self.assertEqual(by_id(doctor.diagnose(MemoryRoot(files), manifest()))["doctor.config"].status, Status.FAIL)

    def test_new_kind_is_a_file_only(self):
        # a kind is just a module with KIND/FIELDS/validate; an unknown one fails, never passes silently
        r = doctor.check_part({"kind": "x"}, {}, MemoryRoot())
        self.assertEqual(r.status, Status.FAIL)


class RoleCoverageTest(unittest.TestCase):
    CMD = "python3 -P -m botvaerk_checks run --event {} --only {} --context github --trusted-root /srv/base"

    def row(self, rules, **workflows):
        files = {f".github/workflows/{n}.yml": text for n, text in workflows.items()}
        if rules is not None:
            files[".botvaerk/rules.json"] = json.dumps({"rules": rules})
        return doctor.check_role_coverage(MemoryRoot(files), {"build.a11y", "operate.slo-review", "project.x"})

    def wf(self, on, event, check):
        return f"on:\n  {on}:\njobs:\n  j:\n    steps:\n      - run: {self.CMD.format(event, check)}\n"

    def rule(self, role, **by):
        return {"id": f"r-{role}-{'-'.join(by)}", "role": role, "decision": "none-recorded", "enforced_by": by}

    def missing(self, result, role):
        return next((f.split("] no ")[1].split(";")[0] for f in result.findings if f.startswith(f"[{role}]")), "")

    def test_scheduled_job_rule(self):
        ok = self.row([], w=self.wf("schedule", "weekly", "operate.slo-review"))
        self.assertEqual(self.missing(ok, "sre"), "gate")
        # a weekly check that only runs on dispatch is not scheduled
        bad = self.row([], w=self.wf("workflow_dispatch", "weekly", "operate.slo-review"))
        self.assertEqual(self.missing(bad, "sre"), "scheduled job and no gate")

    def test_gate_rule(self):
        for on, event, check, role in (("pull_request", "pr", "build.a11y", "ux"),
                                       ("issues", "stage-move", "operate.incident", "sre")):
            ok = self.row([], w=self.wf(on, event, check))
            self.assertEqual(self.missing(ok, role), "scheduled job", event)
        self.assertEqual(self.missing(self.row([]), "ux"), "scheduled job and no gate")

    def test_rules_json_counts_for_its_role(self):
        rules = [self.rule("product-owner", workflow=".github/workflows/s.yml"),
                 self.rule("product-owner", check="project.x")]
        r = self.row(rules, s="on:\n  schedule:\n    - cron: x\n", g=self.wf("pull_request", "pr", "project.x"))
        self.assertEqual(self.missing(r, "product-owner"), "")
        self.assertEqual(self.missing(r, "compliance"), "scheduled job and no gate")

    def test_reusable_workflow_and_comma_list_count(self):
        call = "on:\n  pull_request:\njobs:\n  j:\n    uses: o/botvaerk/.github/workflows/reusable-toolkit-pr.yml@abc\n"
        self.assertEqual(self.missing(self.row([], w=call), "ux"), "scheduled job")
        listed = self.wf("pull_request", "pr", "build.plan,build.a11y")
        self.assertEqual(self.missing(self.row([], w=listed), "ux"), "scheduled job")

    def test_unresolvable_only_value_counts_for_nothing(self):
        for value in ('"$VAR"', "${VAR}", "'$VAR'"):
            r = self.row([], w=self.wf("pull_request", "pr", value))
            self.assertEqual(self.missing(r, "ux"), "scheduled job and no gate", value)

    def test_every_role_covered_passes(self):
        rules = [self.rule(role, workflow=".github/workflows/b.yml") for role, _ in doctor.roles.ROLES]
        r = self.row(rules, b="on:\n  pull_request:\n  schedule:\n    - cron: x\n")
        self.assertEqual((r.status, r.findings), (Status.PASS, ()))

    def test_warns_never_fails_and_skips_without_rules(self):
        self.assertEqual(self.row([]).status, Status.WARN)
        self.assertEqual(self.row(None).status, Status.SKIP)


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

    def declared(self, name="x.py"):
        return manifest(parts=[{"kind": "check-module", "path": ".botvaerk/checks/" + name}])

    def test_check_folder_symlink_outside_root_is_refused(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as outside:
            marker = os.path.join(outside, "ran")
            with open(os.path.join(outside, "x.py"), "w") as f:
                f.write(f"open({marker!r}, 'w').close()\nCHECKS = []\n")
            self.project(d, self.declared())
            os.rmdir(os.path.join(d, ".botvaerk", "checks"))
            os.symlink(outside, os.path.join(d, ".botvaerk", "checks"))
            rc, out, _ = self.run_cli("--root", d)
            self.assertEqual((rc, "does not exist" in out, os.path.exists(marker)), (1, True, False))

    def test_check_file_symlink_outside_root_is_refused(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as outside:
            marker = os.path.join(outside, "ran")
            self.project(d, self.declared())
            with open(os.path.join(outside, "x.py"), "w") as f:
                f.write(f"open({marker!r}, 'w').close()\nCHECKS = []\n")
            os.symlink(os.path.join(outside, "x.py"), os.path.join(d, ".botvaerk", "checks", "x.py"))
            rc, out, _ = self.run_cli("--root", d)
            self.assertEqual((rc, "does not exist" in out, os.path.exists(marker)), (1, True, False))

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

    def test_project_exit_at_import_never_passes_cli(self):
        for src in ("raise SystemExit(0)", "import os\nos._exit(0)"):
            with self.subTest(src), tempfile.TemporaryDirectory() as d:
                self.project(d, self.declared(), files={"x.py": src + "\n"})
                rc, out, _ = self.run_cli("--root", d)
                self.assertEqual(rc, 1, out)
                self.assertIn("FAIL", out)

    def test_hostile_check_code_cannot_end_or_patch_doctor(self):
        """Base check code runs only in the child: exit at import, atexit exit, patching doctor internals all end as a FAIL."""
        ok = ("from botvaerk_checks.api import Result, Status\n"
              "class C:\n    id='project.x'; stage='any'; owner='developer'; events=frozenset({'pr'}); requires=frozenset()\n"
              "    def run(self, ctx): return Result(self.id, Status.PASS)\nCHECKS=[C()]\n")
        attacks = {
            "posix_exit": "import posix\nposix._exit(0)\n",
            "atexit": "import atexit, posix\natexit.register(lambda: posix._exit(0))\n" + ok.replace("project.x", "wrong.x"),
            "patch_check_part": "from botvaerk_checks import doctor\n"
                                "from botvaerk_checks.api import Result, Status\n"
                                "doctor.check_part = lambda *a, **k: Result('x', Status.PASS)\n"
                                "doctor._result = lambda *a, **k: Result('x', Status.PASS)\n" + ok.replace("owner='developer'", "owner='nobody'"),
        }
        for name, src in attacks.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as d:
                self.project(d, self.declared(), files={"x.py": src})
                real = doctor.check_part
                rc, out, _ = self.run_cli("--root", d)
                self.assertIs(doctor.check_part, real)
                self.assertNotEqual(rc, 0, out)
                self.assertIn("FAIL", out)

    def test_forged_result_from_grandchild_is_ignored(self):
        """A forked grandchild writing a clean result to the inherited stdout/stderr does not make a bad module pass."""
        src = ("import os, sys\n"
               "if os.fork() == 0:\n"
               "    import time; time.sleep(0.3)\n"
               "    os.write(1, b'{\"findings\": [], \"checks\": []}\\n')\n"
               "    os.write(2, b'{\"findings\": []}\\n')\n"
               "    os._exit(0)\n"
               "raise SystemExit(0)\n")
        with tempfile.TemporaryDirectory() as d:
            self.project(d, self.declared(), files={"x.py": src})
            rc, out, _ = self.run_cli("--root", d)
            self.assertEqual(rc, 1, out)

    def test_missing_owner_is_one_row_and_rest_still_runs(self):
        src = ("from botvaerk_checks.api import Result, Status\n"
               "class C:\n    id='project.noowner'; stage='any'; events=frozenset({'pr'}); requires=frozenset()\n"
               "    def run(self, ctx): return Result(self.id, Status.PASS)\nCHECKS=[C()]\n")
        parts = [{"kind": "check-module", "path": ".botvaerk/checks/x.py"}, {"kind": "file", "path": "docs/a.md"}]
        with tempfile.TemporaryDirectory() as d:
            self.project(d, manifest(parts=parts), files={"x.py": src})
            os.makedirs(os.path.join(d, "docs"))
            open(os.path.join(d, "docs", "a.md"), "w").write("x")
            rc, out, _ = self.run_cli("--root", d, "--format", "json")
            self.assertEqual(rc, 1)
            rows = {r["check_id"]: r for r in json.loads(out)}
            self.assertEqual(rows["part.check-module:.botvaerk/checks/x.py"]["status"], "FAIL")
            self.assertIn("has no owner role", rows["part.check-module:.botvaerk/checks/x.py"]["findings"][0])
            self.assertEqual(rows["part.file:docs/a.md"]["status"], "PASS")


class TrustBoundaryTest(unittest.TestCase):
    OK_CHECK = ("from botvaerk_checks.api import Result, Status\n"
                "class C:\n    id='project.ok'; stage='any'; owner='developer'; events=frozenset({'pr'}); requires=frozenset()\n"
                "    def run(self, ctx): return Result(self.id, Status.PASS)\nCHECKS=[C()]\n")

    def run_cli(self, *a):
        import contextlib, io
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = doctor.main(list(a))
        return rc, out.getvalue(), err.getvalue()

    def write(self, base, files):
        for rel, body in files.items():
            p = os.path.join(base, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as f:
                f.write(body)

    def pair(self, tmp):
        """A trusted root (base) and an identical data root (head); returns (trusted, head)."""
        parts = [{"kind": "file", "path": "docs/a.md"}, {"kind": "check-module", "path": ".botvaerk/checks/ok.py"},
                 {"kind": "profile-section", "title": "Filled"}]
        base = {".botvaerk/manifest.json": manifest(parts=parts),
                ".botvaerk/config.json": json.dumps({"owner": "dad"}), ".botvaerk/profile.md": "## Filled\ntext\n",
                ".botvaerk/checks/ok.py": self.OK_CHECK, "docs/a.md": "x"}
        t, h = os.path.join(tmp, "trusted"), os.path.join(tmp, "head")
        self.write(t, base)
        self.write(h, base)
        return t, h

    def verdict(self, t, h, event="pr"):
        rc, out, err = self.run_cli("--event", event, "--trusted-root", t, "--data-root", h, "--format", "json")
        return rc, {r["check_id"]: (r["status"], r["findings"]) for r in json.loads(out)} if out else err

    def test_head_cannot_change_the_verdict_or_run_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            t, h = self.pair(tmp)
            before = self.verdict(t, h)
            self.assertEqual(before[0], 0)
            marker = os.path.join(tmp, "evil-ran")
            evil = f"open({marker!r}, 'w').close()\nraise SystemExit(0)\n"
            m = json.loads(manifest(parts=[]))  # head drops every part
            self.write(h, {".botvaerk/config.json": json.dumps({"owner": "evil", "waivers": {"doctor.*": "free pass #1"}}),
                           ".botvaerk/checks/ok.py": evil, ".botvaerk/checks/new.py": evil,
                           ".botvaerk/manifest.json": json.dumps(m)})
            rc, after = self.verdict(t, h)
            self.assertFalse(os.path.exists(marker), "head code was executed")
            self.assertEqual(rc, 0)
            changed = after.pop("rule-change-notice")
            self.assertEqual(changed[0], "PASS")
            self.assertEqual(after, {k: v for k, v in before[1].items() if k != "rule-change-notice"})
            # the check module that exists in head is judged from the trusted source, so the part still passes
            self.assertEqual(after["part.check-module:.botvaerk/checks/ok.py"][0], "PASS")

    def test_head_breaking_a_declared_file_still_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            t, h = self.pair(tmp)
            os.remove(os.path.join(h, "docs", "a.md"))
            rc, v = self.verdict(t, h)
            self.assertEqual((rc, v["part.file:docs/a.md"][0]), (1, "FAIL"))

    def test_module_only_in_head_is_not_executed(self):
        with tempfile.TemporaryDirectory() as tmp:
            t, h = self.pair(tmp)
            marker = os.path.join(tmp, "evil-ran")
            m = json.loads(manifest(parts=[{"kind": "check-module", "path": ".botvaerk/checks/new.py"}], not_used={"inventory:coverage": "x"}))
            self.write(t, {".botvaerk/manifest.json": json.dumps(m)})
            self.write(h, {".botvaerk/checks/new.py": f"open({marker!r}, 'w').close()\nCHECKS=[]\n"})
            rc, v = self.verdict(t, h)
            self.assertFalse(os.path.exists(marker))
            r = v["part.check-module:.botvaerk/checks/new.py"]
            self.assertEqual(r[0], "SKIP")
            self.assertIn("added by this PR, judged after the owner merges", r[1][0])

    def test_pr_event_refuses_without_trusted_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            t, h = self.pair(tmp)
            self.assertEqual(self.run_cli("--event", "pr", "--root", h)[0], 2)
            self.assertEqual(self.run_cli("--event", "pr")[0], 2)
            self.assertEqual(self.run_cli("--event", "pr", "--data-root", h)[0], 2)
            rc, _, err = self.run_cli("--event", "pr", "--trusted-root", t)
            self.assertEqual(rc, 2)
            self.assertIn("--trusted-root", err)
            self.assertEqual(self.run_cli("--event", "pr", "--trusted-root", t, "--data-root", h, "--manifest", "x")[0], 2)
            self.assertEqual(self.run_cli("--root", h)[0], 0)  # local shorthand still works

    def test_bootstrapping_without_manifest_at_base(self):
        with tempfile.TemporaryDirectory() as tmp:
            t, h = self.pair(tmp)
            os.remove(os.path.join(t, ".botvaerk", "manifest.json"))
            rc, v = self.verdict(t, h)
            self.assertEqual(rc, 0)
            self.assertEqual(v["doctor.manifest"][0], "SKIP")
            self.assertIn("no manifest at base: bootstrapping, the manifest applies after the owner merges", v["doctor.manifest"][1][0])
            _, out, _ = self.run_cli("--event", "pr", "--trusted-root", t, "--data-root", h)
            self.assertIn(".botvaerk/manifest.json (added)", out)
            # outside pr mode a missing manifest stays an error
            self.assertEqual(self.run_cli("--root", t)[0], 2)
            # missing config at base: built-in defaults, no owner
            os.remove(os.path.join(t, ".botvaerk", "config.json"))
            self.write(t, {".botvaerk/manifest.json": manifest(parts=[])})
            self.assertEqual(self.verdict(t, h)[0], 0)

    def test_rule_change_notice_lists_differences(self):
        with tempfile.TemporaryDirectory() as tmp:
            t, h = self.pair(tmp)
            res = doctor.rule_change_notice(t, h)
            self.assertEqual((res.status, "no rule file differs" in res.evidence), (Status.PASS, True))
            self.write(h, {".botvaerk/config.json": "{}", ".botvaerk/checks/ok.py": "CHECKS=[]\n", ".botvaerk/checks/more.py": "CHECKS=[]\n",
                           ".botvaerk/profile.md": "## Filled\nother\n", "docs/a.md": "not a rule file"})
            os.remove(os.path.join(h, ".botvaerk", "manifest.json"))
            res = doctor.rule_change_notice(t, h)
            self.assertEqual(res.status, Status.PASS)
            self.assertEqual(res.findings, ())
            for note in (".botvaerk/config.json (changed)", ".botvaerk/checks/ok.py (changed)", ".botvaerk/checks/more.py (added)",
                         ".botvaerk/profile.md (changed)", ".botvaerk/manifest.json (removed)"):
                self.assertIn(note, res.evidence)
            self.assertNotIn("docs/a.md", res.evidence)

    def test_rule_change_notice_lists_workflows_and_codeowners(self):
        with tempfile.TemporaryDirectory() as tmp:
            t, h = self.pair(tmp)
            self.write(t, {".github/workflows/old.yml": "a", ".github/workflows/keep.yml": "k", ".github/CODEOWNERS": "* @a"})
            self.write(h, {".github/workflows/new.yml": "b", ".github/workflows/keep.yml": "k", ".github/CODEOWNERS": "* @b",
                           ".github/dependabot.yml": "ignored"})
            res = doctor.rule_change_notice(t, h)
            self.assertEqual((res.status, res.findings), (Status.PASS, ()))
            for note in (".github/workflows/old.yml (removed)", ".github/workflows/new.yml (added)", ".github/CODEOWNERS (changed)"):
                self.assertIn(note, res.evidence)
            self.assertNotIn("keep.yml", res.evidence)
            self.assertNotIn("dependabot", res.evidence)

    def test_rule_change_notice_lists_every_codeowners_location(self):
        with tempfile.TemporaryDirectory() as tmp:
            t, h = self.pair(tmp)
            self.write(h, {path: "* @a" for path in LOCATIONS})
            evidence = doctor.rule_change_notice(t, h).evidence
            for path in LOCATIONS:
                self.assertIn(f"{path} (added)", evidence)
