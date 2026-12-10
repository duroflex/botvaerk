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
        data["pr"].update(base_ref="batch/1", user="duroflex")
        fx = fixture_file(d, data)
        rc, out, err = cli3("run", "--event", "pr", "--fixture", fx, "--format", "json",
                            "--trusted-root", trusted, "--data-root", head)
        res = {r["check_id"]: r["status"] for r in json.loads(out)}
        self.assertEqual(res["build.base-allowed"], "PASS", out)
        self.assertEqual(res["build.base-is-main"], "PASS", out)
        # the fixture has no linked issue, so the issue-based stage gates legitimately fail; everything else must not
        no_issue = {"ready.test-plan", "validate.qa-report"}
        self.assertNotIn("FAIL", [s for k, s in res.items() if k not in no_issue], out)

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
