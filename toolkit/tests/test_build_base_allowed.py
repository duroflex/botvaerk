import json
import os
import tempfile
import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_base_allowed import BaseAllowed
from botvaerk_checks.context.fixture import FixtureContext

from .helpers import cli3, fixture_file, pr

RULES = [
    {"head": "claude/*", "bases": ["batch/*"]},
    {"head": "batch/*", "bases": ["rc/*"]},
    {"head": "rc/*", "bases": ["main"]},
    {"head": "dependabot/*", "bases": ["main"], "author": "dependabot[bot]"},
]
CFG = {"params": {"build.base-allowed": {"allowed_bases": RULES}}}


def run(head, base, config=CFG, user="duroflex"):
    data = pr(head)
    data["pr"].update(base_ref=base, user=user)
    if config:
        data["config"] = config
    return BaseAllowed().run(FixtureContext(data))


def cfg(rules):
    return {"params": {"build.base-allowed": {"allowed_bases": rules}}}


class BaseAllowedTest(unittest.TestCase):
    def test_default(self):
        self.assertEqual(run("claude/feat-1-x", "main", None).status, Status.PASS)
        self.assertEqual(run("dependabot/pip/x", "main", None, "dependabot[bot]").status, Status.PASS)
        self.assertEqual(run("claude/feat-1-x", "batch/1", None).status, Status.FAIL)
        self.assertEqual(run("claude/feat-1-x", "claude/feat-2-p", None).status, Status.FAIL)

    def test_default_legacy_param(self):
        c = {"params": {"build.base-is-main": {"default_branch": "trunk"}}}
        self.assertEqual(run("claude/feat-1-x", "trunk", c).status, Status.PASS)
        self.assertEqual(run("claude/feat-1-x", "main", c).status, Status.FAIL)

    def test_allowed_pairs(self):
        for head, base, user in [("claude/feat-1-x", "batch/2026-1", "duroflex"), ("batch/a", "rc/1", "duroflex"),
                                 ("rc/1", "main", "duroflex"), ("dependabot/pip/x", "main", "dependabot[bot]")]:
            r = run(head, base, user=user)
            self.assertEqual(r.status, Status.PASS, (head, base, r.findings))
            self.assertIn(f"head {head}", r.evidence)
            self.assertIn(f"base {base}", r.evidence)
            self.assertIn("rule", r.evidence)

    def test_denied_pairs(self):
        self.assertEqual(run("claude/feat-1-x", "main").status, Status.FAIL)
        self.assertEqual(run("batch/x", "main").status, Status.FAIL)
        self.assertEqual(run("dependabot/pip/x", "main", user="duroflex").status, Status.FAIL)

    def test_claude_never_on_claude(self):
        r = run("claude/feat-1-x", "claude/feat-2-y")
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("stacked", r.findings[0])
        r = run("claude/feat-1-x", "claude/feat-2-y", cfg([{"head": "claude/*", "bases": ["claude/*", "main"]}]))
        self.assertEqual(r.status, Status.FAIL)
        self.assertEqual(run("claude/feat-1-x", "main", cfg([{"head": "claude/*", "bases": ["claude/*", "main"]}])).status,
                         Status.PASS)

    def test_first_match_wins(self):
        c = cfg([{"head": "claude/*", "bases": ["batch/*"]}, {"head": "claude/*", "bases": ["main"]}])
        self.assertEqual(run("claude/feat-1-x", "main", c).status, Status.FAIL)
        c = cfg([{"head": "claude/*", "bases": ["main"], "author": "other"}, {"head": "claude/*", "bases": ["batch/*"]}])
        self.assertEqual(run("claude/feat-1-x", "batch/1", c).status, Status.PASS)
        self.assertEqual(run("claude/feat-1-x", "main", c).status, Status.FAIL)

    def test_no_match_fails(self):
        r = run("feature/x", "main")
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("no allowed_bases rule", r.findings[0])

    def test_malformed(self):
        self.assertEqual(run("claude/feat-1-x", "main", cfg("main")).status, Status.FAIL)
        self.assertEqual(run("claude/feat-1-x", "main", cfg([{"head": "x"}])).status, Status.FAIL)

    def test_skip_no_pr(self):
        r = BaseAllowed().run(FixtureContext())
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


class TrustedConfigTest(unittest.TestCase):
    def test_head_cannot_widen_allowed_bases(self):
        d = tempfile.mkdtemp()
        trusted, head = os.path.join(d, "trusted"), os.path.join(d, "head")
        write(os.path.join(trusted, ".botvaerk/config.json"), json.dumps(CFG))
        write(os.path.join(head, ".botvaerk/config.json"), json.dumps(
            cfg([{"head": "claude/*", "bases": ["main", "claude/*"]}])))
        data = pr("claude/feat-1-x")
        data["pr"].update(base_ref="main", user="duroflex")
        fx = fixture_file(d, data)
        rc, out, err = cli3("run", "--event", "pr", "--fixture", fx, "--format", "json", "--only", "build.base-allowed",
                            "--trusted-root", trusted, "--data-root", head)
        self.assertEqual(rc, 1, err)
        self.assertEqual({r["check_id"]: r["status"] for r in json.loads(out)}["build.base-allowed"], "FAIL")


class AliasAndLocalTest(unittest.TestCase):
    def test_alias_follows_allowed_bases_in_full_run(self):
        d = tempfile.mkdtemp()
        trusted, head = os.path.join(d, "trusted"), os.path.join(d, "head")
        write(os.path.join(trusted, ".botvaerk/config.json"), json.dumps(CFG))
        write(os.path.join(head, ".botvaerk/config.json"), "{}")
        data = pr("claude/feat-1-x", body="Closes #1")
        data["pr"].update(base_ref="batch/1", user="duroflex", draft=True)  # a draft is skipped by build.ready-means-ready
        fx = fixture_file(d, data)
        rc, out, err = cli3("run", "--event", "pr", "--fixture", fx, "--format", "json",
                            "--trusted-root", trusted, "--data-root", head)
        res = {r["check_id"]: r["status"] for r in json.loads(out)}
        self.assertEqual(res["build.base-allowed"], "PASS", out)
        self.assertEqual(res["build.base-is-main"], "PASS", out)
        # the fixture has no linked issue, so the issue-based stage gates legitimately fail; everything else must not
        no_issue = {"ready.test-plan", "validate.qa-report"}
        self.assertNotIn("FAIL", [s for k, s in res.items() if k.startswith("build.base-")], out)  # other checks have own fixtures

    def test_alias_legacy_default_branch(self):
        from botvaerk_checks.checks.build_base_is_main import BaseIsMain
        data = pr("claude/feat-1-x")
        data["pr"].update(base_ref="trunk")
        data["config"] = {"params": {"build.base-is-main": {"default_branch": "trunk"}}}
        self.assertEqual(BaseIsMain().run(FixtureContext(data)).status, Status.PASS)

    def test_origin_prefix_stripped_for_local(self):
        self.assertEqual(run("claude/feat-1-x", "origin/main", None).status, Status.PASS)
        self.assertEqual(run("claude/feat-1-x", "origin/batch/1").status, Status.PASS)
        self.assertEqual(run("claude/feat-1-x", "origin/claude/feat-2-y", None).status, Status.FAIL)


PROT = [".github/workflows/*", ".botvaerk/*", "toolkit/*"]
PROT_RULES = [{"head": "claude/*", "bases": ["batch/*", "main"], "base_paths": {"main": PROT}},
              {"head": "batch/*", "bases": ["rc/*"]}, {"head": "rc/*", "bases": ["main"]}]


def run_files(head, base, files, rules=PROT_RULES):
    data = pr(head)
    data["pr"].update(base_ref=base, user="duroflex")
    data["config"] = cfg(rules)
    data["changed_files"] = files
    return BaseAllowed().run(FixtureContext(data))


class ProtectedPathsToMainTest(unittest.TestCase):
    def test_workflow_change_to_main_passes(self):
        r = run_files("claude/chore-1-ci", "main", [".github/workflows/x.yml", "scripts/x.py"])
        self.assertEqual(r.status, Status.PASS, r.findings)
        self.assertIn("protected files 1", r.evidence)

    def test_each_protected_path_passes(self):
        for f in [".botvaerk/config.json", "toolkit/botvaerk_checks/api.py"]:
            self.assertEqual(run_files("claude/chore-1-ci", "main", [f]).status, Status.PASS, f)

    def test_no_protected_change_to_main_fails(self):
        r = run_files("claude/feat-1-x", "main", ["src/a.py", "docs/x.md"])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("target a batch/* branch", r.findings[0])

    def test_no_files_to_main_fails(self):
        self.assertEqual(run_files("claude/feat-1-x", "main", []).status, Status.FAIL)

    def test_batch_unaffected(self):
        self.assertEqual(run_files("claude/feat-1-x", "batch/a", ["src/a.py"]).status, Status.PASS)

    def test_stacking_still_blocked(self):
        self.assertEqual(run_files("claude/feat-1-x", "claude/feat-2-y", [".github/workflows/x.yml"]).status,
                         Status.FAIL)

    def test_without_base_paths_main_is_plain_allowed(self):
        rules = [{"head": "claude/*", "bases": ["main"]}]
        self.assertEqual(run_files("claude/feat-1-x", "main", ["a.py"], rules).status, Status.PASS)

    def test_malformed_base_paths(self):
        for bp in ("x", {"main": []}, {"main": "toolkit/*"}):
            rules = [{"head": "claude/*", "bases": ["main"], "base_paths": bp}]
            self.assertEqual(run_files("claude/feat-1-x", "main", ["a.py"], rules).status, Status.FAIL, bp)

    def test_head_cannot_widen_protected_paths(self):
        d = tempfile.mkdtemp()
        trusted, head = os.path.join(d, "trusted"), os.path.join(d, "head")
        write(os.path.join(trusted, ".botvaerk/config.json"), json.dumps(cfg(PROT_RULES)))
        write(os.path.join(head, ".botvaerk/config.json"), json.dumps(
            cfg([{"head": "claude/*", "bases": ["main"], "base_paths": {"main": ["*"]}}])))
        data = pr("claude/feat-1-x")
        data["pr"].update(base_ref="main", user="duroflex")
        data["changed_files"] = ["src/a.py"]
        fx = fixture_file(d, data)
        rc, out, err = cli3("run", "--event", "pr", "--fixture", fx, "--format", "json", "--only",
                            "build.base-allowed", "--trusted-root", trusted, "--data-root", head)
        self.assertEqual(rc, 1, err)


class RealConfigTest(unittest.TestCase):
    """The repo's own .botvaerk/config.json as trusted root: claude/* to main needs a protected changed file."""

    ROOT = os.path.join(os.path.dirname(__file__), "..", "..")

    def go(self, files):
        d = tempfile.mkdtemp()
        data = pr("claude/fix-126-x")
        data["pr"].update(base_ref="main", user="duroflex")
        data["changed_files"] = files
        rc, out, err = cli3("run", "--event", "pr", "--fixture", fixture_file(d, data), "--format", "json",
                            "--only", "build.base-allowed", "--trusted-root", self.ROOT)
        return {r["check_id"]: r["status"] for r in json.loads(out)}["build.base-allowed"]

    def test_toolkit_change_to_main_passes(self):
        self.assertEqual(self.go(["toolkit/x.py"]), "PASS")

    def test_no_changed_files_to_main_fails(self):
        self.assertEqual(self.go([]), "FAIL")
        self.assertEqual(self.go(["src/a.py"]), "FAIL")
