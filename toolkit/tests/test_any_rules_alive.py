import datetime
import json
import os
import subprocess
import unittest
from unittest import mock

from botvaerk_checks import doctor, roles
from botvaerk_checks.api import Status
from botvaerk_checks.checks.any_rules_alive import RulesAlive, builtin_check_ids, rules_in_use
from botvaerk_checks.context.fixture import FixtureContext
from botvaerk_checks.context.github import ForgeContext
from botvaerk_checks.lib import rules as rl
from botvaerk_checks.root import MemoryRoot, SplitRoot
from botvaerk_forge import GitHubForge
from botvaerk_forge.client import GhApi

TODAY = datetime.date(2026, 12, 12)
RUN = "https://github.com/o/r/actions/runs/1"
ISSUE = "https://github.com/o/r/issues/5"
WF = ".github/workflows/ci.yml"
ONLINE = {"1": {"conclusion": "success", "path": ".github/workflows/ci.yml", "run_started_at": "2026-12-01T10:00:00Z"}}
ADR_URL = "https://github.com/o/r/blob/main/docs/adr/1.md"
WF_TEXT = "on: pull_request\njobs:\n  x:\n    steps:\n      - run: python3 -P -m botvaerk_checks run --event pr --only build.pr-size --context github --trusted-root /tmp/base\n"


def wf(cmd, on="pull_request"):
    """A minimal workflow that runs `cmd` as a step."""
    return f"on: {on}\njobs:\n  a:\n    steps:\n      - run: {cmd}\n"


def rule(**over):
    r = {"id": "r1", "role": "qa", "decision": ISSUE, "enforced_by": {"check": "build.pr-size"},
         "evidence_run": RUN, "run_posted_at": ISSUE, "last_run": "2026-12-01", "max_age_days": 30}
    r.update(over)
    return {k: v for k, v in r.items() if v is not None}


ALLOW = {"params": {"any.rules-alive": {"allow_unverified": True}}}
POSTED = {"o/r#5": [f"the run: {RUN}"]}


def run(rules, tree=(), files=None, known=("build.pr-size",), config=None, trusted=None, strict=False, **extra):
    """Fixture run. Offline runs would WARN (UNVERIFIED) so tests opt in with allow_unverified unless strict=True."""
    text = rules if isinstance(rules, str) else json.dumps({"rules": rules})
    all_files = {rl.PATH: text, WF: WF_TEXT, **(files or {})}
    cfg = config or {}
    if not strict:
        cfg = {**cfg, "params": {**cfg.get("params", {}), "any.rules-alive": {"allow_unverified": True, **cfg.get("params", {}).get("any.rules-alive", {})}}}
    if "runs" in extra:
        extra.setdefault("threads", POSTED)
    data = {"tree": list(tree) or sorted(all_files), "files": all_files, "config": cfg, **extra}
    if trusted is not None:
        data["trusted_files"] = trusted
    ctx = FixtureContext(data)
    return RulesAlive(today=TODAY, known_checks=lambda: known).run(ctx)


def one(test, r, text):
    test.assertEqual(r.status, Status.FAIL, r)
    test.assertEqual(len(r.findings), 1, r.findings)
    test.assertIn(text, r.findings[0])
    test.assertIn("[qa]", r.findings[0])
    return r


class LookupErrorTest(unittest.TestCase):
    """A run or thread lookup that fails never counts as verified."""

    def check(self, code, out="", err="", boom=None):
        def gh(cmd, **kw):
            if boom:
                raise boom
            return mock.Mock(returncode=code, stdout=out, stderr=err)
        ctx = FixtureContext({"tree": [rl.PATH, WF], "files": {rl.PATH: json.dumps({"rules": [rule()]}), WF: WF_TEXT}, "runs": {}})
        forge = ForgeContext("o/r", 1, GitHubForge(api=GhApi("o/r", run=gh)))
        ctx.run_info, ctx.thread_texts = forge.run_info, forge.thread_texts
        return RulesAlive(today=TODAY, known_checks=lambda: ["build.pr-size"]).run(ctx)

    def test_bad_json_fails(self):
        r = self.check(0, "<html>")
        self.assertEqual(r.status, Status.FAIL, r)
        self.assertIn("unreadable answer", " ".join(r.findings))

    def test_answer_that_is_not_an_object_fails(self):
        for out in ("[]", '["x"]', '"ok"', "7", "true"):
            r = self.check(0, out)
            self.assertEqual(r.status, Status.FAIL, out)
            self.assertIn("unreadable answer", " ".join(r.findings), out)

    def test_refused_failed_or_slow_lookup_is_unverified(self):
        for kw in ({"code": 1, "err": "gh: Forbidden (HTTP 403)"}, {"code": 1, "err": "gh: Bad Gateway (HTTP 502)"},
                   {"code": 0, "boom": subprocess.TimeoutExpired("gh", 1)}):
            r = self.check(**kw)
            self.assertEqual(r.status, Status.WARN, kw)
            self.assertIn("UNVERIFIED", r.findings[0])

    def test_404_is_does_not_exist(self):
        r = self.check(1, err="gh: Not Found (HTTP 404)")
        self.assertEqual(r.status, Status.FAIL, r)
        self.assertIn("does not exist", " ".join(r.findings))


class AliveTest(unittest.TestCase):
    def test_alive_rule_passes_and_says_offline(self):
        r = run([rule()])
        self.assertEqual(r.status, Status.PASS)
        self.assertIn("1 rules", r.evidence)
        self.assertIn("OFFLINE", r.evidence)

    def test_workflow_enforcement_passes_when_file_exists(self):
        r = run([rule(enforced_by={"workflow": WF})])
        self.assertEqual(r.status, Status.PASS)

    def test_project_check_found_in_trusted_registry(self):
        ctx = FixtureContext({"files": {rl.PATH: json.dumps({"rules": [rule(enforced_by={"check": "project.mine"})]}),
                                        WF: wf("python3 -P -m botvaerk_checks run --event pr --only project.mine --context github --trusted-root /tmp/base")},
                              "trusted_checks": {"project.mine": object()}, "config": ALLOW})
        self.assertEqual(RulesAlive(today=TODAY).run(ctx).status, Status.PASS)

    def test_builtin_ids_used_without_registry_or_injection(self):
        self.assertIn("build.pr-size", builtin_check_ids())
        ctx = FixtureContext({"files": {rl.PATH: json.dumps({"rules": [rule()]}), WF: WF_TEXT}, "config": ALLOW})
        self.assertEqual(RulesAlive(today=TODAY).run(ctx).status, Status.PASS)

    def test_injected_known_checks_may_be_a_dict(self):
        ctx = FixtureContext({"files": {rl.PATH: json.dumps({"rules": [rule()]}), WF: WF_TEXT}, "config": ALLOW})
        self.assertEqual(RulesAlive(today=TODAY, known_checks=lambda: {"build.pr-size": None}).run(ctx).status, Status.PASS)

    def test_default_today_is_utc_today(self):
        ctx = FixtureContext({"files": {rl.PATH: json.dumps({"rules": [rule(last_run=rl.utc_today().isoformat())]}), WF: WF_TEXT}, "config": ALLOW})
        self.assertEqual(RulesAlive(known_checks=lambda: ["build.pr-size"]).run(ctx).status, Status.PASS)


class FailureModeTest(unittest.TestCase):
    def test_no_enforcement(self):
        for by in (None, {}, {"check": "  "}):
            with self.subTest(by=by):
                one(self, run([rule(enforced_by=by)]), "no enforcing check or workflow")

    def test_enforced_by_wrong_shape_is_a_file_error(self):
        for by in ("x", ["a"], {"cheque": "a"}, {"check": 3}):
            with self.subTest(by=by):
                self.assertEqual(run([rule(enforced_by=by)]).status, Status.FAIL)

    def test_check_does_not_exist(self):
        one(self, run([rule(enforced_by={"check": "build.nope"})]), "check 'build.nope', which does not exist")

    def test_project_check_not_in_registry_does_not_exist(self):
        one(self, run([rule(enforced_by={"check": "project.ghost"})], files={".botvaerk/checks/z.py": "# project.ghost"}), "project.ghost")

    def test_substring_of_a_project_id_does_not_count(self):
        ctx = FixtureContext({"files": {rl.PATH: json.dumps({"rules": [rule(enforced_by={"check": "project.a"})]}), WF: "x project.a"},
                              "trusted_checks": {"project.abc": object()}})
        self.assertEqual(RulesAlive(today=TODAY).run(ctx).status, Status.FAIL)

    def test_workflow_does_not_exist(self):
        one(self, run([rule(enforced_by={"workflow": ".github/workflows/gone.yml"})]),
            "workflow '.github/workflows/gone.yml', which does not exist")

    def test_workflow_must_be_a_workflow_file(self):
        for path in ("README.md", rl.PATH):
            with self.subTest(path=path):
                one(self, run([rule(enforced_by={"workflow": path})], files={"README.md": "x"}), "neither a file under .github/workflows/")

    def test_cronjob_manifest_counts_as_workflow(self):
        r = run([rule(enforced_by={"workflow": "deploy/cron.yaml"})], files={"deploy/cron.yaml": "apiVersion: batch/v1\nkind: CronJob\n"})
        self.assertEqual(r.status, Status.PASS)

    def test_check_exists_but_not_wired(self):
        one(self, run([rule()], files={WF: "run: echo hi"}), "no workflow runs it")

    def test_both_enforcers_must_hold(self):
        one(self, run([rule(enforced_by={"check": "build.pr-size", "workflow": ".github/workflows/nope.yml"})]), "nope.yml")

    def test_no_real_run_recorded(self):
        for over in ({"evidence_run": None}, {"last_run": None}, {"evidence_run": "not a link"}, {"last_run": "yesterday"},
                     {"evidence_run": "http://a"}, {"evidence_run": 5}, {"last_run": 20261201},
                     {"evidence_run": "https://github.com/<owner>/<repo>/actions/runs/<run-id>"},
                     {"evidence_run": "https://github.com/o/r/actions/runs/abc"}, {"evidence_run": "https://example.com/o/r/actions/runs/1"},
                     {"evidence_run": "https://github.com/o/r/actions"}):
            with self.subTest(over=over):
                one(self, run([rule(**over)]), "no real run recorded")

    def test_run_url_forms_that_are_real(self):
        for url in ("https://github.com/o/r/actions/runs/1", "https://github.com/o/r/actions/runs/123/attempts/2",
                    "https://github.com/o-x/r.y_z/actions/runs/9/"):
            with self.subTest(url=url):
                self.assertEqual(run([rule(evidence_run=url)]).status, Status.PASS)

    def test_future_last_run(self):
        one(self, run([rule(last_run="2099-01-01")]), "is in the future")
        one(self, run([rule(last_run="2026-12-13")]), "is in the future")
        self.assertEqual(run([rule(last_run="2026-12-12")]).status, Status.PASS)  # today is fine

    def test_timestamps_are_read_in_utc(self):
        self.assertEqual(rl.parse_date("2026-12-01T23:00:00+14:00"), datetime.date(2026, 12, 1))
        self.assertEqual(rl.parse_date("2026-12-01T01:00:00+14:00"), datetime.date(2026, 11, 30))
        self.assertEqual(rl.parse_date("2026-12-01T10:00:00Z"), datetime.date(2026, 12, 1))
        self.assertEqual(rl.parse_date("2026-12-01T10:00:00"), datetime.date(2026, 12, 1))
        self.assertEqual(run([rule(last_run="2026-12-01T10:00:00Z")]).status, Status.PASS)
        for bad in ("2026-13-01", "12/01/2026", "", None, 5, "2026-12-01x"):
            self.assertIsNone(rl.parse_date(bad), bad)
        self.assertEqual(rl.utc_today(), datetime.datetime.now(datetime.timezone.utc).date())

    def test_last_run_too_old(self):
        one(self, run([rule(last_run="2026-10-01")]), "last ran 72 days ago, the limit is 30")

    def test_boundary_age_is_alive(self):
        self.assertEqual(run([rule(last_run="2026-11-12")]).status, Status.PASS)  # exactly 30 days
        self.assertEqual(run([rule(last_run="2026-11-11")]).status, Status.FAIL)  # 31

    def test_default_max_age_from_param_and_default(self):
        self.assertEqual(run([rule(max_age_days=None, last_run="2026-10-20")]).status, Status.FAIL)  # 53 > 30
        self.assertEqual(run([rule(max_age_days=None, last_run="2026-11-12")]).status, Status.PASS)  # 30 == default
        cfg = {"params": {"any.rules-alive": {"default_max_age_days": 90}}}
        self.assertEqual(run([rule(max_age_days=None, last_run="2026-10-20")], config=cfg).status, Status.PASS)

    def test_default_limit_is_30_days(self):
        self.assertEqual(rl.DEFAULT_MAX_AGE_DAYS, 30)
        self.assertEqual(run([rule(max_age_days=None, last_run="2026-11-11")]).status, Status.FAIL)  # 31 days

    def test_default_max_age_bounds(self):
        self.assertEqual(rl.check_default_max_age(None), 30)
        self.assertEqual((rl.check_default_max_age(1), rl.check_default_max_age(365)), (1, 365))
        for v in (0, 366):
            with self.assertRaises(rl.RulesError):
                rl.check_default_max_age(v)

    def test_bad_params_fail_clearly_not_crash(self):
        for v in ("30", 0, -1, 10 ** 9, True, 1.5):
            with self.subTest(v=v):
                r = run([rule()], config={"params": {"any.rules-alive": {"default_max_age_days": v}}})
                self.assertEqual(r.status, Status.FAIL)
                self.assertIn("default_max_age_days", r.findings[0])
                self.assertNotIn("crashed", r.findings[0])

    def test_bad_rule_max_age_is_a_file_error(self):
        for v in (0, -3, 366, "30", True, 2.5, 99999):
            with self.subTest(v=v):
                r = run([rule(max_age_days=v)])
                self.assertEqual(r.status, Status.FAIL)
                self.assertIn("max_age_days", r.findings[0])
        self.assertEqual(run([rule(max_age_days=365, last_run="2026-12-01")]).status, Status.PASS)
        self.assertEqual(run([rule(max_age_days=1, last_run="2026-12-11")]).status, Status.PASS)

    def test_decision_required(self):
        for d in (None, "", "  ", {"u": 1}, 5, "not a decision", "../adr.md", "/etc/x.md"):
            with self.subTest(d=d):
                self.assertEqual(run([rule(decision=d)]).status, Status.FAIL)
        one(self, run([rule(decision=None)]), "has no decision")
        one(self, run([rule(decision="nonsense")]), "not a link or an ADR path")

    def test_adr_found_in_base_only(self):
        adr = "docs/adr/0001-x.md"
        in_base = run([rule(decision=adr)], trusted={rl.PATH: json.dumps({"rules": [rule(decision=adr)]}), WF: WF_TEXT, adr: "x"})
        self.assertEqual(in_base.status, Status.PASS)
        in_head = run([rule(decision=adr)], files={adr: "x"}, trusted={rl.PATH: json.dumps({"rules": [rule(decision=adr)]}), WF: WF_TEXT})
        one(self, in_head, "ADR 'docs/adr/0001-x.md', which does not exist")  # a PR cannot add the ADR that vouches for itself

    def test_decision_may_be_an_adr_path_that_exists(self):
        ok = run([rule(decision="docs/adr/0001-x.md")], files={"docs/adr/0001-x.md": "# ADR"})
        self.assertEqual(ok.status, Status.PASS)
        one(self, run([rule(decision="docs/adr/0009-gone.md")]), "ADR 'docs/adr/0009-gone.md', which does not exist")

    def test_none_recorded_is_a_warning_not_a_pass(self):
        r = run([rule(decision="none-recorded", run_posted_at=None)])
        self.assertEqual(r.status, Status.WARN)
        self.assertIn("records no decision", r.findings[0])

    def test_none_recorded_with_other_flag_fails(self):
        self.assertEqual(run([rule(decision="none-recorded", enforced_by=None)]).status, Status.FAIL)

    def test_decided_rule_without_posted_run_link(self):
        for posted in (None, "not a url", "<where>", 5):
            with self.subTest(posted=posted):
                one(self, run([rule(run_posted_at=posted)]), "run link is not posted there")

    def test_run_must_not_predate_the_decision(self):
        one(self, run([rule(decided_on="2026-12-05")]), "before it was decided on 2026-12-05")
        self.assertEqual(run([rule(decided_on="2026-12-01")]).status, Status.PASS)
        one(self, run([rule(decided_on="2026-12-01", run_posted_on="2026-11-30")]), "posted on 2026-11-30, before the decision")
        self.assertEqual(run([rule(decided_on="2026-12-01", run_posted_on="2026-12-01")]).status, Status.PASS)
        self.assertEqual(run([rule(run_posted_on="2020-01-01")]).status, Status.PASS)  # no decided_on: nothing to compare
        self.assertEqual(run([rule(decided_on="2026-12-01T10:00:00Z", last_run="2026-12-01")]).status, Status.PASS)

    def test_flags_group_by_role_in_evidence(self):
        r = run([rule(), rule(id="r2", role="sre", enforced_by=None), rule(id="r3", role="sre", last_run="2020-01-01")])
        self.assertEqual(r.status, Status.FAIL)
        self.assertEqual(len(r.findings), 2)
        self.assertTrue(all(f.startswith("[sre]") for f in r.findings))
        self.assertIn("sre: 2 flagged (r2: no-enforcement, r3: stale-run)", r.evidence)

    def test_exact_role_required(self):
        for role in (" qa ", "QA", "wizard", None):
            with self.subTest(role=role):
                r = run([rule(role=role)])
                self.assertEqual(r.status, Status.FAIL)
                self.assertIn("role", r.findings[0])


class ContractTest(unittest.TestCase):
    def test_identity(self):
        c = RulesAlive()
        self.assertEqual((c.id, c.stage, c.owner), ("any.rules-alive", "any", "flow"))
        self.assertEqual(c.events, frozenset({"pr", "weekly", "local"}))
        self.assertEqual(c.requires, frozenset({"tree"}))

    def test_flag_names_are_stable(self):
        self.assertEqual([rl.NO_DECISION, rl.DECISION_NONE, rl.NO_ENFORCEMENT, rl.ENFORCER_MISSING, rl.NOT_WIRED, rl.NO_RUN, rl.FUTURE_RUN,
                          rl.RUN_UNVERIFIED, rl.RUN_BEFORE_DECISION, rl.STALE, rl.RUN_NOT_POSTED],
                         ["no-decision", "decision-none-recorded", "no-enforcement", "enforcer-missing", "not-wired", "no-run", "future-run",
                          "run-unverified", "run-before-decision", "stale-run", "run-not-posted"])
        self.assertEqual(rl.WARN_FLAGS, {"decision-none-recorded"})

    def test_per_rule_limit_beats_default(self):
        self.assertEqual(run([rule(max_age_days=5, last_run="2026-12-01")]).status, Status.FAIL)  # 11 days
        self.assertEqual(run([rule(max_age_days=90, last_run="2026-10-13")]).status, Status.PASS)  # 60 days

    def test_adr_decision_needs_posted_link_too(self):
        r = run([rule(decision="docs/adr/1.md", run_posted_at=None)], files={"docs/adr/1.md": "x"})
        one(self, r, "decided at docs/adr/1.md but its run link is not posted there")

    def test_posted_on_must_be_a_date(self):
        self.assertEqual(run([rule(run_posted_on="later")]).status, Status.FAIL)
        self.assertIn("run_posted_on must be a date", run([rule(run_posted_on="later")]).findings[0])

    def test_yaml_extension_workflows_are_read(self):
        r = run([rule()], files={WF: "run: echo", ".github/workflows/b.yaml": WF_TEXT})
        self.assertEqual(r.status, Status.PASS)
        r = run([rule()], files={WF: "run: echo", ".github/workflows/b.txt": WF_TEXT})
        self.assertEqual(r.status, Status.FAIL)

    def test_run_date_may_come_from_updated_at(self):
        info = {"conclusion": "success", "path": WF, "updated_at": "2026-12-01T10:00:00Z"}
        self.assertEqual(run([rule()], runs={"1": info}).status, Status.PASS)

    def test_evidence_lists_modes_and_findings_join(self):
        r = run([rule(enforced_by=None, last_run="2020-01-01")])
        self.assertIn("1 rules, read from the base commit; UNVERIFIED (OFFLINE): run links and posting places checked by syntax only, not looked up on GitHub; product-owner: alive; ux: alive; developer: alive; sre: alive; architect: alive; compliance: alive; qa: 2 flagged (", r.evidence)
        self.assertIn("(r1: no-enforcement, r1: stale-run)", r.evidence)

    def test_exact_messages(self):
        one(self, run([rule(last_run="2099-01-01")]), "rule 'r1' last_run 2099-01-01 is in the future (today is 2026-12-12 UTC); set the real run date")
        one(self, run([rule(decision="nonsense")]), "rule 'r1' has decision 'nonsense', which is not a link or an ADR path (docs/adr/....md)")
        one(self, run([rule(enforced_by={"check": "build.nope"})]), "rule 'r1' names check 'build.nope', which does not exist; build it or fix the id")
        one(self, run([rule(last_run="2026-10-01")]), "rule 'r1' last ran 72 days ago, the limit is 30; run it again and update last_run")
        one(self, run([rule(decided_on="2026-12-05")]), "rule 'r1' last ran on 2026-12-01, before it was decided on 2026-12-05; run the enforcement after the decision")
        one(self, run([rule(decided_on="2026-12-01", run_posted_on="2026-11-30")]), "rule 'r1' run link was posted on 2026-11-30, before the decision on 2026-12-01; post it after")
        one(self, run([rule(run_posted_at=None)]), f"rule 'r1' is decided at {ISSUE} but its run link is not posted there; post the evidence_run link in that issue, ADR or PR and set run_posted_at to that link")
        one(self, run([rule(enforced_by={"workflow": "gone.yml"})]), "rule 'r1' names workflow 'gone.yml', which does not exist; add it or fix the path")
        w = run([rule(decision="none-recorded")])
        self.assertEqual(w.findings, ("[qa] rule 'r1' records no decision (none-recorded); record the issue, ADR or PR where it was agreed",))
        self.assertEqual(rl.parse_date(" 2026-12-01 "), datetime.date(2026, 12, 1))
        self.assertEqual(run([rule(evidence_run=" " + RUN)]).status, Status.FAIL)  # padding is not a link
        with self.assertRaises(rl.RulesError) as cm:
            rl.parse(json.dumps({"rules": [rule(max_age_days=0)]}))
        self.assertEqual(str(cm.exception), ".botvaerk/rules.json: rule 'r1' max_age_days must be a whole number from 1 to 365, got 0")
        with self.assertRaises(rl.RulesError) as cm:
            rl.parse(json.dumps({"rules": [rule(zeta=1, alpha=2)]}))
        self.assertIn("unknown fields: alpha, zeta", str(cm.exception))
        with self.assertRaises(rl.RulesError) as cm:
            rl.parse("{x")
        self.assertIn("is not valid JSON: ", str(cm.exception))
        with self.assertRaises(rl.RulesError) as cm:
            rl.parse("[]")
        self.assertEqual(str(cm.exception), '.botvaerk/rules.json must be an object {"rules": [...]}')
        with self.assertRaises(rl.RulesError) as cm:
            rl.parse(json.dumps({"rules": [rule()], "b": 1, "a": 1}))
        self.assertIn("unknown top-level keys: a, b;", str(cm.exception))
        with self.assertRaises(rl.RulesError) as cm:
            rl.check_default_max_age("x")
        self.assertEqual(str(cm.exception), "params default_max_age_days must be a whole number from 1 to 365, got 'x'")

    def test_verifier_messages(self):
        r = VerifiedRunTest().run_with({"conclusion": "failure", "path": "other.yml", "created_at": "2026-11-02T10:00:00Z"})
        self.assertEqual(r.findings[0:3], (
            "[qa] rule 'r1' evidence_run concluded 'failure', not success; link a green run",
            "[qa] rule 'r1' evidence_run ran workflow 'other.yml', not the enforcing one (.github/workflows/ci.yml)",
            "[qa] rule 'r1' evidence_run ran on 2026-11-02 (UTC), not on last_run 2026-12-01; set last_run to the run date"))
        self.assertEqual(VerifiedRunTest().run_with(None).findings, ("[qa] rule 'r1' evidence_run does not exist on GitHub; link a real run",))
        self.assertIn("an unknown date (UTC), not on last_run", VerifiedRunTest().run_with({"conclusion": "success", "path": WF}).findings[0])
        two = VerifiedRunTest().run_with({**RUN_OK, "created_at": None, "run_started_at": "2026-11-01T00:00:00Z", "updated_at": "2026-11-02T00:00:00Z"})
        self.assertIn("ran on 2026-11-01, 2026-11-02 (UTC)", two.findings[0])

    def test_wiring_message_lists_workflows(self):
        r = run([rule(enforced_by={"check": "build.pr-size", "workflow": "x.yml"})], files={"x.yml": "x"})
        self.assertEqual(len(r.findings), 1)



class TrustBoundaryTest(unittest.TestCase):
    def good(self):
        return json.dumps({"rules": [rule()]})

    def test_rules_come_from_base_not_head(self):
        # base declares a stale rule; the PR head rewrote it to look alive
        stale = json.dumps({"rules": [rule(last_run="2020-01-01")]})
        r = run([rule()], trusted={rl.PATH: stale, WF: WF_TEXT})
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("last ran", r.findings[0])

    def test_pr_deleting_rules_file_does_not_pass_or_skip(self):
        ctx = FixtureContext({"files": {WF: WF_TEXT}, "trusted_files": {rl.PATH: self.good(), WF: WF_TEXT}, "config": ALLOW})
        self.assertEqual(RulesAlive(today=TODAY, known_checks=lambda: ["build.pr-size"]).run(ctx).status, Status.PASS)  # judged by base
        bad = FixtureContext({"files": {WF: WF_TEXT}, "trusted_files": {rl.PATH: json.dumps({"rules": [rule(last_run="2020-01-01")]}), WF: WF_TEXT}})
        self.assertEqual(RulesAlive(today=TODAY, known_checks=lambda: ["build.pr-size"]).run(bad).status, Status.FAIL)

    def test_pr_emptying_rules_file_is_judged_by_base(self):
        r = run([], trusted={rl.PATH: json.dumps({"rules": [rule(enforced_by=None)]}), WF: WF_TEXT})
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("no enforcing", r.findings[0])

    def test_rules_file_added_by_the_pr_is_not_read(self):
        r = run([rule(enforced_by=None)], trusted={WF: WF_TEXT})
        self.assertEqual(r.status, Status.SKIP)
        self.assertIn("at the base commit", r.findings[0])

    def test_missing_file_skips_with_explicit_message(self):
        r = RulesAlive(today=TODAY).run(FixtureContext())
        self.assertEqual(r.status, Status.SKIP)
        self.assertIn("no .botvaerk/rules.json at the base commit and no manifest or params say rules are in use", r.findings[0])

    def test_missing_file_fails_when_rules_are_in_use(self):
        for data in ({"config": {"params": {"any.rules-alive": {"required": True}}}},
                     {"trusted_files": {".botvaerk/manifest.json": '{"stages": {}, "x": "any.rules-alive"}'}},
                     {"trusted_files": {".botvaerk/manifest.json": "mentions .botvaerk/rules.json"}}):
            with self.subTest(data=data):
                r = RulesAlive(today=TODAY).run(FixtureContext(data))
                self.assertEqual(r.status, Status.FAIL)
                self.assertIn("missing at the base commit", r.findings[0])

    def test_rules_in_use_is_conservative(self):
        ctx = FixtureContext({"config": {"params": {"any.rules-alive": {"required": "yes"}}}})
        self.assertFalse(rules_in_use(ctx, ctx.config.params("any.rules-alive")))
        self.assertFalse(rules_in_use(object(), {}))  # a context without a trusted view: not in use

    def test_empty_rules_list_fails(self):
        r = run([])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("declares no rules", r.findings[0])

    def test_workflows_are_read_from_base(self):
        r = run([rule()], trusted={rl.PATH: self.good(), WF: "run: echo none"})  # head wired it, base did not
        one(self, r, "no workflow runs it")

    def test_rule_file_notice_lists_rules_json(self):
        from botvaerk_checks.checks.build_rule_change_notice import RuleChangeNotice, is_rule_file
        self.assertTrue(is_rule_file(rl.PATH))
        r = RuleChangeNotice().run(FixtureContext({"changed_files": [rl.PATH]}))
        self.assertIn(rl.PATH, r.evidence)


class WorkflowProblemTest(unittest.TestCase):
    def test_workflow_problem(self):
        files = {".github/workflows/a.yml": "x", "a.yml": "x", "c.yaml": "kind: CronJob\n", "d.yaml": "# kind: CronJob", "e.md": "kind: CronJob"}
        probs = {p: rl.workflow_problem(p, files.get) for p in (".github/workflows/a.yml", "a.yml", "c.yaml", "d.yaml", "e.md", "gone.yml", 5)}
        self.assertIsNone(probs[".github/workflows/a.yml"])
        self.assertIsNone(probs["c.yaml"])
        self.assertIn("neither", probs["a.yml"])
        self.assertIn("neither", probs["d.yaml"])
        self.assertIn("neither", probs["e.md"])
        self.assertEqual((probs["gone.yml"], probs[5]), ("does not exist", "does not exist"))


RUN_OK = {"conclusion": "success", "path": WF + "@refs/heads/main", "created_at": "2026-12-01T10:00:00Z", "name": "ci"}


class VerifiedRunTest(unittest.TestCase):
    def run_with(self, info, **over):
        return run([rule(**over)], runs={"1": info} if info is not None else {})

    def test_verified_run_passes_and_says_so(self):
        r = self.run_with(RUN_OK)
        self.assertEqual(r.status, Status.PASS)
        self.assertIn("verified via the GitHub API", r.evidence)
        self.assertNotIn("OFFLINE", r.evidence)

    def test_run_not_found(self):
        one(self, self.run_with(None), "does not exist on GitHub")

    def test_run_not_success(self):
        one(self, self.run_with({**RUN_OK, "conclusion": "failure"}), "concluded 'failure', not success")
        one(self, self.run_with({**RUN_OK, "conclusion": None, "status": "in_progress"}), "concluded 'in_progress'")

    def test_run_of_another_workflow(self):
        one(self, self.run_with({**RUN_OK, "path": ".github/workflows/other.yml"}), "not the enforcing one (.github/workflows/ci.yml)")

    def test_run_on_another_date(self):
        one(self, self.run_with({**RUN_OK, "created_at": "2026-11-02T10:00:00Z"}), "ran on 2026-11-02 (UTC), not on last_run 2026-12-01")

    def test_run_without_dates(self):
        one(self, self.run_with({"conclusion": "success", "path": WF}), "an unknown date")

    def test_date_may_match_any_of_the_run_timestamps(self):
        info = {**RUN_OK, "created_at": "2026-11-30T23:00:00Z", "run_started_at": "2026-12-01T00:30:00Z"}
        self.assertEqual(self.run_with(info).status, Status.PASS)

    def test_workflow_enforcer_matches_run_path(self):
        ok = run([rule(enforced_by={"workflow": WF})], runs={"1": RUN_OK})
        self.assertEqual(ok.status, Status.PASS)
        bad = run([rule(enforced_by={"workflow": WF})], files={".github/workflows/o.yml": "x"}, runs={"1": {**RUN_OK, "path": ".github/workflows/o.yml"}})
        one(self, bad, "not the enforcing one")

    def test_context_that_cannot_ask_github_is_offline(self):
        from botvaerk_checks.checks.any_rules_alive import _verifier
        self.assertIsNone(_verifier(object(), []))
        self.assertIsNone(_verifier(FixtureContext(), []))
        self.assertIsNotNone(_verifier(FixtureContext({"runs": {}}), []))

    def test_run_without_path_names_the_run(self):
        r = run([rule()], runs={"1": {**RUN_OK, "path": None, "name": "mystery"}})
        one(self, r, "ran workflow 'mystery'")

    def test_no_enforcing_workflow_known_skips_the_workflow_comparison(self):
        r = run([rule(enforced_by=None)], runs={"1": {**RUN_OK, "path": "whatever"}})
        self.assertEqual(len(r.findings), 1)  # only no-enforcement

    def test_unreal_link_is_not_looked_up(self):
        r = run([rule(evidence_run="https://github.com/<owner>/<repo>/actions/runs/<id>")], runs={})
        one(self, r, "no real run recorded")


class FileProblemTest(unittest.TestCase):
    def test_bad_files_fail(self):
        cases = ["{nope", "[]", '{"rules": {}}', '{"rules": [1]}', '{"rules": [{"id": "a"}]}',
                 json.dumps({"rules": [rule(role="wizard")]}), json.dumps({"rules": [rule(extra=1)]}),
                 json.dumps({"rules": [rule(), rule()]}), '{"rules": [], "rules": []}',
                 json.dumps({"rules": [rule()], "extra": 1}), '{"rules":' + "[" * 5000 + "]" * 5000 + "}",
                 json.dumps({"rules": [rule(decided_on="soon")]}), json.dumps({"rules": [rule(id=" ")]})]
        for text in cases:
            with self.subTest(text=text[:60]):
                self.assertEqual(run(text).status, Status.FAIL)

    def test_unknown_top_level_message(self):
        r = run(json.dumps({"rules": [rule()], "extra": 1}))
        self.assertIn("unknown top-level keys: extra", r.findings[0])

    def test_rule_number_in_message(self):
        with self.assertRaises(rl.RulesError) as cm:
            rl.parse('{"rules": [{"id": "a", "role": "qa"}, {"role": "qa"}]}')
        self.assertIn("rule #2 needs a text id", str(cm.exception))

    def test_error_messages_name_the_rule(self):
        with self.assertRaises(rl.RulesError) as cm:
            rl.parse(json.dumps({"rules": [rule(), rule(id="r2", role="x")]}))
        self.assertIn("rule 'r2' has unknown role 'x'", str(cm.exception))


class LivenessTest(unittest.TestCase):
    def test_lines_cover_every_role_in_order(self):
        lines = roles.liveness({"qa": [("r1", "stale-run", "x")]})
        self.assertEqual(len(lines), len(roles.ROLES))
        self.assertIn("qa: 1 flagged (r1: stale-run)", lines)
        self.assertIn("flow: alive", lines)
        self.assertEqual([l.split(":")[0] for l in lines], [n for n, _ in roles.ROLES])

    def test_all_alive(self):
        self.assertTrue(all(l.endswith(": alive") for l in roles.liveness({})))

    def test_blocking(self):
        self.assertFalse(rl.blocking({}))
        self.assertFalse(rl.blocking({"qa": [("r", rl.DECISION_NONE, "s")]}))
        self.assertTrue(rl.blocking({"qa": [("r", rl.DECISION_NONE, "s"), ("r", rl.STALE, "s")]}))


class DoctorLivenessTest(unittest.TestCase):
    def root(self, rules=None, extra=None):
        files = {WF: WF_TEXT, **(extra or {})}
        if rules is not None:
            files[rl.PATH] = rules if isinstance(rules, str) else json.dumps({"rules": rules})
        return MemoryRoot(files)

    def test_skip_without_rules_file(self):
        self.assertEqual(doctor.check_role_liveness(self.root(), set(), TODAY).status, Status.SKIP)

    def test_pass_lists_every_role_alive(self):
        r = doctor.check_role_liveness(self.root([rule()]), {"build.pr-size"}, TODAY)
        self.assertEqual(r.status, Status.PASS)
        self.assertIn("qa: alive", r.evidence)

    def test_fail_lists_flagged_rules_per_role(self):
        r = doctor.check_role_liveness(self.root([rule(enforced_by={"check": "x.y"}), rule(id="r2", role="sre", run_posted_at=None)]),
                                       {"build.pr-size"}, TODAY)
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("qa: 1 flagged (r1: enforcer-missing)", r.evidence)
        self.assertIn("sre: 1 flagged (r2: run-not-posted)", r.evidence)
        self.assertTrue(r.findings[0].startswith("[qa]"))

    def test_workflow_checked_through_root(self):
        by = [rule(enforced_by={"workflow": ".github/workflows/a.yml"})]
        ok = doctor.check_role_liveness(self.root(by, {".github/workflows/a.yml": "x"}), set(), TODAY)
        bad = doctor.check_role_liveness(self.root(by), set(), TODAY)
        self.assertEqual((ok.status, bad.status), (Status.PASS, Status.FAIL))

    def test_check_must_be_wired(self):
        r = doctor.check_role_liveness(self.root([rule()], {WF: "run: echo"}), {"build.pr-size"}, TODAY)
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("not-wired", r.evidence)

    def test_none_recorded_is_a_warning(self):
        r = doctor.check_role_liveness(self.root([rule(decision="none-recorded")]), {"build.pr-size"}, TODAY)
        self.assertEqual(r.status, Status.WARN)

    def test_malformed_file_fails(self):
        self.assertEqual(doctor.check_role_liveness(self.root("{nope"), set(), TODAY).status, Status.FAIL)

    def test_bad_param_fails_instead_of_a_traceback(self):
        root = self.root([rule()], {".botvaerk/config.json": json.dumps({"params": {"any.rules-alive": {"default_max_age_days": "30"}}})})
        r = doctor.check_role_liveness(root, {"build.pr-size"}, TODAY)
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("default_max_age_days", r.findings[0])

    def test_default_max_age_param_and_default_fallback(self):
        late = rule(max_age_days=None, last_run="2026-10-20")
        self.assertEqual(doctor.check_role_liveness(self.root([late]), {"build.pr-size"}, TODAY).status, Status.FAIL)
        root = self.root([late], {".botvaerk/config.json": json.dumps({"params": {"any.rules-alive": {"default_max_age_days": 90}}})})
        self.assertEqual(doctor.check_role_liveness(root, {"build.pr-size"}, TODAY).status, Status.PASS)

    def test_today_defaults_to_utc_today(self):
        r = doctor.check_role_liveness(self.root([rule(last_run=rl.utc_today().isoformat())]), {"build.pr-size"})
        self.assertEqual(r.status, Status.PASS)

    def test_reads_rules_from_the_trusted_side(self):
        trusted = self.root([rule(enforced_by=None)])
        head = self.root([rule()])
        r = doctor.check_role_liveness(SplitRoot(trusted, head), {"build.pr-size"}, TODAY)
        self.assertEqual(r.status, Status.FAIL)
        gone = doctor.check_role_liveness(SplitRoot(self.root(), head), {"build.pr-size"}, TODAY)
        self.assertEqual(gone.status, Status.SKIP)  # the head's rules.json is ignored

    def test_adr_path_checked(self):
        r = doctor.check_role_liveness(self.root([rule(decision="docs/adr/1.md")]), {"build.pr-size"}, TODAY)
        self.assertIn("does not exist", r.findings[0])
        ok = doctor.check_role_liveness(self.root([rule(decision="docs/adr/1.md")], {"docs/adr/1.md": "x"}), {"build.pr-size"}, TODAY)
        self.assertEqual(ok.status, Status.PASS)

    def test_adr_only_in_the_head_does_not_exist_and_split_root_has_the_repo(self):
        trusted = MemoryRoot({WF: WF_TEXT, rl.PATH: json.dumps({"rules": [rule(decision="docs/adr/1.md")]})})
        trusted.repo = "o/r"
        root = SplitRoot(trusted, MemoryRoot({"docs/adr/1.md": "x"}))
        self.assertEqual(root.repo, "o/r")
        r = doctor.check_role_liveness(root, {"build.pr-size"}, TODAY)
        self.assertIn("does not exist", r.findings[0])
        reuse = f"on: pull_request\njobs:\n  t:\n    uses: {REUSE}\n    with:\n      toolkit_ref: {SHA}\n"
        trusted = MemoryRoot({WF: reuse, rl.PATH: json.dumps({"rules": [rule()]})})
        trusted.repo = "o/r"
        r = doctor.check_role_liveness(SplitRoot(trusted, MemoryRoot({})), {"build.pr-size"}, TODAY)
        self.assertNotIn("not-wired", r.evidence)  # the reusable form needs the repo's owner


if __name__ == "__main__":
    unittest.main()


class SecondRoundTest(unittest.TestCase):
    """QA re-check findings on #191: each probe that used to pass must now fail or be flagged."""
    OK = {"1": RUN_OK}
    DECISION_TEXT = {"o/r#5": ["decided here"]}

    def v(self, threads=None, runs=None, **over):
        return run([rule(**over)], runs=runs or self.OK, threads=threads if threads is not None else POSTED)

    def test_run_of_another_repository_fails(self):
        r = run([rule(evidence_run="https://github.com/evil/fork/actions/runs/1")], runs=self.OK, threads={"o/r#5": ["https://github.com/evil/fork/actions/runs/1"]})
        one(self, r, "is a run of evil/fork, not of this repository (o/r)")
        self.assertEqual(run([rule(evidence_run="https://github.com/O/R/actions/runs/1")], runs=self.OK, threads={"o/r#5": ["https://github.com/O/R/actions/runs/1"]}).status, Status.PASS)

    def test_posted_at_must_be_a_github_issue_pr_or_adr_even_offline(self):
        for url in ("https://example.com/x", "https://github.com/o/r/actions/runs/1", "https://github.com/o/r"):
            with self.subTest(url=url):
                one(self, run([rule(run_posted_at=url)]), "is not a link to an issue, PR or ADR on GitHub")
        for url in ("https://github.com/o/r/issues/5", "https://github.com/o/r/pull/5#issuecomment-9", "https://github.com/o/r/blob/main/docs/adr/0001-x.md"):
            self.assertEqual(run([rule(run_posted_at=url)]).status, Status.PASS, url)

    def test_posted_thread_must_contain_the_run_link(self):
        self.assertEqual(self.v().status, Status.PASS)
        one(self, self.v(threads={"o/r#5": ["nothing here"]}), "does not contain the evidence_run link")
        one(self, self.v(threads={"o/r#5": ["https://github.com/o/r/actions/runs/12"]}), "does not contain the evidence_run link")  # 12 is not 1
        self.assertEqual(self.v(threads={"o/r#5": ["x", "comment " + RUN + "/attempts/2"]}).status, Status.PASS)  # a comment counts

    def test_posted_thread_must_exist_and_be_in_this_repository(self):
        one(self, self.v(threads={}), "does not exist")
        one(self, self.v(run_posted_at="https://github.com/evil/fork/issues/5"), "points at evil/fork, not this repository (o/r)")

    def test_posted_thread_must_be_the_decision_or_linked_from_it(self):
        other = "https://github.com/o/r/issues/9"
        threads = {"o/r#9": [f"posted {RUN}"], "o/r#5": ["the decision, no link"]}
        one(self, self.v(threads=threads, run_posted_at=other), "is not the decision thread")
        threads["o/r#5"] = [f"decision, see {other}"]
        self.assertEqual(self.v(threads=threads, run_posted_at=other).status, Status.PASS)
        threads["o/r#5"] = ["decision, see #9"]
        self.assertEqual(self.v(threads=threads, run_posted_at=other).status, Status.PASS)
        threads["o/r#5"] = ["decision, see #99 and #90"]  # not #9
        one(self, self.v(threads=threads, run_posted_at=other), "is not the decision thread")
        self.assertEqual(self.v(run_posted_at=ISSUE + "#issuecomment-3").status, Status.PASS)  # same thread, comment anchor

    def test_decision_must_be_of_this_repository_online(self):
        r = self.v(decision="https://example.com/x", run_posted_at="https://github.com/o/r/issues/9", threads={"o/r#9": [RUN]})
        one(self, r, "cannot be tied to the decision")
        r = self.v(decision="https://github.com/evil/fork/issues/1")
        one(self, r, "it is in evil/fork")

    def test_adr_decision_is_tied_through_its_file(self):
        adr = "docs/adr/0001-x.md"
        files = {adr: f"# ADR\nrun: {RUN}"}
        r = run([rule(decision=adr, run_posted_at=f"https://github.com/o/r/blob/main/{adr}")], files=files, runs=self.OK)
        self.assertEqual(r.status, Status.PASS)
        r = run([rule(decision=adr, run_posted_at=ISSUE)], files={adr: "# ADR, see https://github.com/o/r/issues/5"}, runs=self.OK)
        self.assertEqual(r.status, Status.PASS)
        r = run([rule(decision=adr, run_posted_at=ISSUE)], files={adr: "# ADR no link"}, runs=self.OK)
        one(self, r, "does not link to it")

    def test_offline_is_unverified_and_warns_unless_allowed(self):
        r = run([rule()], strict=True)
        self.assertEqual(r.status, Status.WARN)
        self.assertIn("UNVERIFIED", r.findings[0])
        self.assertIn("UNVERIFIED (OFFLINE)", r.evidence)
        ok = run([rule()], config={"params": {"any.rules-alive": {"allow_unverified": True}}}, strict=True)
        self.assertEqual(ok.status, Status.PASS)
        self.assertIn("UNVERIFIED (OFFLINE)", ok.evidence)  # still says so
        for v in ("true", 1, "yes"):
            self.assertEqual(run([rule()], config={"params": {"any.rules-alive": {"allow_unverified": v}}}, strict=True).status, Status.WARN)

    def test_offline_blocking_flag_still_fails(self):
        self.assertEqual(run([rule(enforced_by=None)], strict=True).status, Status.FAIL)

    def test_verified_run_passes_without_allow(self):
        r = run([rule()], runs=self.OK, threads=POSTED, strict=True)
        self.assertEqual(r.status, Status.PASS)
        self.assertIn("verified via the GitHub API", r.evidence)

    def test_refused_lookup_is_unverified_not_a_crash(self):
        from botvaerk_checks.context.github import GhError

        class Refusing(FixtureContext):
            def run_info(self, *a):
                raise GhError("403")
        data = {"files": {rl.PATH: json.dumps({"rules": [rule()]}), WF: WF_TEXT}, "runs": {}, "threads": POSTED}
        r = RulesAlive(today=TODAY, known_checks=lambda: ["build.pr-size"]).run(Refusing(data))
        self.assertEqual(r.status, Status.WARN)
        self.assertIn("actions: read", r.evidence)

    def test_no_trusted_root_with_rules_in_head_fails(self):
        from botvaerk_checks.context.trust import TrustDefaults
        from botvaerk_checks.config import Config

        class Raw(TrustDefaults):
            config = Config({})
            read = staticmethod(lambda p: json.dumps({"rules": [rule()]}) if p == rl.PATH else None)
        r = RulesAlive(today=TODAY).run(Raw())
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("no trusted root", r.findings[0])

        class Empty(Raw):
            read = staticmethod(lambda p: None)
        self.assertEqual(RulesAlive(today=TODAY).run(Empty()).status, Status.SKIP)  # nothing to judge, no rules file

    def test_github_context_has_no_trusted_root_by_itself(self):
        from botvaerk_checks.context.github import GitHubContext
        self.assertFalse(GitHubContext("o/r", 1, gh=lambda p: None).has_trusted_root)


class EmptyTextIsNotPostedTest(unittest.TestCase):
    """QA 3 B1: an empty issue body or ADR is a real, empty text that does not hold the run link."""

    def online(self, rules, **kw):
        return run(rules, runs=ONLINE, strict=True, **kw)

    def test_P1_empty_issue_body_and_no_comments_fails(self):
        for text in ("", "  ", "\n"):
            with self.subTest(text=text):
                r = self.online([rule()], threads={"o/r#5": [text]})
                one(self, r, "does not contain the evidence_run link")

    def test_posted_issue_with_the_link_passes(self):
        self.assertEqual(self.online([rule()], threads={"o/r#5": ["", f"run {RUN}"]}).status, Status.PASS)

    def test_P3_posted_elsewhere_with_empty_decision_thread_fails(self):
        r = self.online([rule(run_posted_at="https://github.com/o/r/issues/6")], threads={"o/r#5": [""], "o/r#6": [RUN]})
        one(self, r, "is not the decision thread")

    def test_P4_empty_adr_does_not_hold_the_link(self):
        r = self.online([rule(decision="docs/adr/1.md", run_posted_at=ADR_URL)], files={"docs/adr/1.md": ""})
        self.assertEqual(r.status, Status.FAIL)
        self.assertTrue(any("does not contain the evidence_run link" in f for f in r.findings), r.findings)

    def test_P5_adr_only_in_the_pr_head_does_not_exist(self):
        rules = [rule(decision="docs/adr/1.md", run_posted_at=ADR_URL)]
        trusted = {rl.PATH: json.dumps({"rules": rules}), WF: WF_TEXT}
        r = self.online(rules, files={"docs/adr/1.md": RUN}, trusted=trusted)
        self.assertEqual(r.status, Status.FAIL)
        self.assertTrue(any("ADR 'docs/adr/1.md', which does not exist" in f for f in r.findings), r.findings)
        ok = self.online(rules, files={"docs/adr/1.md": RUN}, trusted={**trusted, "docs/adr/1.md": f"run {RUN}"})
        self.assertEqual(ok.status, Status.PASS, ok.findings)

    def test_failed_lookup_is_unverified_not_a_finding(self):
        from botvaerk_checks.context.github import GhError

        class Broken(FixtureContext):
            def thread_texts(self, repo, n):
                raise GhError("403")
        files = {rl.PATH: json.dumps({"rules": [rule()]}), WF: WF_TEXT}
        ctx = Broken({"tree": sorted(files), "files": files, "config": {}, "runs": ONLINE})
        r = RulesAlive(today=TODAY, known_checks=lambda: ("build.pr-size",)).run(ctx)
        self.assertEqual(r.status, Status.WARN, r)
        self.assertIn("UNVERIFIED", " ".join(r.findings))


class Pr:
    events = frozenset({"pr", "local"})
    stage = "build"


class Weekly:
    events = frozenset({"weekly", "local"})
    stage = "any"


CID = "build.pr-size"
CMD = f"python3 -P -m botvaerk_checks run --event pr --only {CID} --context github --trusted-root /tmp/base"
SHA = "a" * 40
REUSE = f"o/botvaerk/.github/workflows/reusable-toolkit-pr.yml@{SHA}"


def wired(text, cid=CID, check=Pr(), repo="o/r"):
    return rl.wired_workflows(cid, check, {"w.yml": text}, repo)


def step_wf(*step_lines, on="pull_request", extra=""):
    """A workflow with one step made of the given lines (the first gets the `- `)."""
    body = "\n".join(("      - " if i == 0 else "        ") + l for i, l in enumerate(step_lines))
    return f"on: {on}\n{extra}jobs:\n  a:\n    runs-on: x\n    steps:\n{body}\n"


def block_wf(*lines):
    return step_wf("run: |", *[f"  {l}" for l in lines])


def job_wf(job_lines, on="pull_request", extra=""):
    return f"on: {on}\n{extra}jobs:\n  t:\n" + "".join(f"    {l}\n" for l in job_lines)


class StructuredWiringTest(unittest.TestCase):
    """A rule is wired only through two structured forms; everything else is not wired (fail closed)."""

    def test_form_2_positive_controls(self):
        base = f"python3 -P -m botvaerk_checks run --event pr --only {CID} --context github"
        for run_line in (CMD, f"env A=1 {CMD}", f"A=1 B=2 {CMD}", f"python3 -I -m botvaerk_checks run --event pr --only {CID} --context github --trusted-root /tmp/base",
                         f"{base} --repo o/r --pr 5 --base main --trusted-root /tmp/base --data-root d",
                         f'{base} --repo "$REPO" --pr "$PR_NUMBER" --trusted-root "$RUNNER_TEMP/trusted-base"',
                         f'{base} --trusted-root "$RUNNER_TEMP"',
                         f"python3 -P -m botvaerk_checks run --only {CID} --event pr --context github --trusted-root /tmp/base",
                         f"python -P -m botvaerk_checks run --event pr --only {CID} --context github --trusted-root /tmp/base"):
            with self.subTest(run_line=run_line):
                self.assertEqual(wired(step_wf(f"run: {run_line}")), ["w.yml"])
        self.assertEqual(wired(step_wf("run: |", f"  {CMD}")), ["w.yml"])  # a block that is exactly the one line
        self.assertEqual(wired(step_wf("if: true", f"run: {CMD}")), ["w.yml"])
        self.assertEqual(wired(step_wf(f"run: {CMD}", "working-directory: x", "env:", "  A: b")), ["w.yml"])
        weekly = "python3 -P -m botvaerk_checks run --event weekly --only any.x --context github --trusted-root /tmp/base"
        self.assertEqual(wired(step_wf(f"run: {weekly}", on="schedule"), "any.x", Weekly()), ["w.yml"])

    def test_form_1_positive_controls(self):
        self.assertEqual(wired(job_wf([f"uses: {REUSE}", "with:", f"  toolkit_ref: {SHA}"])), ["w.yml"])
        self.assertEqual(wired(job_wf([f"uses: {REUSE}", "with:", f"  toolkit_ref: {SHA}", "  event: pr"])), ["w.yml"])
        self.assertEqual(wired(job_wf(["uses: ./.github/workflows/reusable-toolkit-pr.yml", "with:", f"  toolkit_ref: {SHA}"]), repo="duroflex/botvaerk"), ["w.yml"])

    def test_form_1_botvaerk_may_leave_toolkit_ref_out_on_its_local_copy(self):
        local = "uses: ./.github/workflows/reusable-toolkit-pr.yml"
        for lines in ([local], [local, "with:", "  event: pr"]):
            with self.subTest(lines=lines):
                self.assertEqual(wired(job_wf(lines), repo="duroflex/botvaerk"), ["w.yml"])
        for name, lines, repo in (("a fork of the name", [local], "o/botvaerk"), ("a project", [local], "o/r"),
                                  ("empty ref", [local, "with:", '  toolkit_ref: ""'], "duroflex/botvaerk"),
                                  ("empty with", [local, "with:"], "duroflex/botvaerk"),
                                  ("unknown input", [local, "with:", "  only: x"], "duroflex/botvaerk"),
                                  ("if", ["if: false", local], "duroflex/botvaerk"),
                                  ("remote", [f"uses: {REUSE.replace('o/', 'duroflex/', 1)}"], "duroflex/botvaerk"),
                                  ("remote with no ref", [f"uses: {REUSE.replace('o/', 'duroflex/', 1)}", "with:", "  event: pr"], "duroflex/botvaerk")):
            with self.subTest(name):
                self.assertEqual(wired(job_wf(lines), repo=repo), [])

    def test_form_1_old_path_counts_for_one_release(self):
        """#393: `toolkit-pr.yml` was renamed to `reusable-toolkit-pr.yml` in 0.14.0."""
        ok = ["with:", f"  toolkit_ref: {SHA}"]
        for path in ("reusable-toolkit-pr.yml", "toolkit-pr.yml"):
            with self.subTest(path):
                self.assertEqual(wired(job_wf([f"uses: o/botvaerk/.github/workflows/{path}@{SHA}", *ok])), ["w.yml"])
        # the local copy has no old file in this repository, so only the new name counts there
        self.assertEqual(wired(job_wf(["uses: ./.github/workflows/toolkit-pr.yml", *ok]), repo="o/botvaerk"), [])

    def test_old_path_is_removed_after_one_release(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "..", "plugins", "botvaerk", ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
            version = tuple(int(x) for x in json.load(f)["version"].split("."))
        old = bool(rl._REUSABLE.match(f"o/botvaerk/.github/workflows/toolkit-pr.yml@{SHA}"))
        self.assertFalse(old and version >= (0, 16, 0), "#393: stop accepting toolkit-pr.yml in lib/rules.py (and toolkit/README.md)")

    def test_form_1_needs_the_same_sha_and_known_inputs(self):
        tag = "o/botvaerk/.github/workflows/reusable-toolkit-pr.yml@toolkit-v1.2.3"
        other = "b" * 40
        for name, lines in {
            "mutable tag": [f"uses: {tag}", "with:", f"  toolkit_ref: {SHA}"], "tag as ref": [f"uses: {tag}", "with:", "  toolkit_ref: toolkit-v1.2.3"],
            "no with": [f"uses: {REUSE}"], "no toolkit_ref": [f"uses: {REUSE}", "with:", "  event: pr"],
            "other sha": [f"uses: {REUSE}", "with:", f"  toolkit_ref: {other}"], "short ref": [f"uses: {REUSE}", "with:", "  toolkit_ref: abc"],
            "only (no such input)": [f"uses: {REUSE}", "with:", f"  toolkit_ref: {SHA}", f"  only: {CID}"],
            "unknown input": [f"uses: {REUSE}", "with:", f"  toolkit_ref: {SHA}", "  x: y"],
            "event expression": [f"uses: {REUSE}", "with:", f"  toolkit_ref: {SHA}", "  event: ${{ inputs.e }}"],
            "event escaped key": [f"uses: {REUSE}", "with:", f"  toolkit_ref: {SHA}", '  "\\x65vent": weekly'],
            "if escaped key": ['"\\x69f": false', f"uses: {REUSE}", "with:", f"  toolkit_ref: {SHA}"],
            "local no ref elsewhere": ["uses: ./.github/workflows/reusable-toolkit-pr.yml"],
        }.items():
            with self.subTest(name):
                self.assertEqual(wired(job_wf(lines)), [])

    def test_form_1_negatives(self):
        no = {
            "other owner": f"evil/botvaerk/.github/workflows/reusable-toolkit-pr.yml@{SHA}",
            "other repo": f"o/other/.github/workflows/reusable-toolkit-pr.yml@{SHA}",
            "branch ref": "o/botvaerk/.github/workflows/reusable-toolkit-pr.yml@main",
            "short sha": "o/botvaerk/.github/workflows/reusable-toolkit-pr.yml@abc",
            "upper sha": f"o/botvaerk/.github/workflows/reusable-toolkit-pr.yml@{'A' * 40}",
            "doctor": f"o/botvaerk/.github/workflows/reusable-toolkit-doctor.yml@{SHA}",
            "tag workflow": f"o/botvaerk/.github/workflows/release-toolkit-tag.yml@{SHA}",
            "noop toolkit": f"o/botvaerk/.github/workflows/toolkit-noop.yml@{SHA}",
            "local copy in a project": "./.github/workflows/reusable-toolkit-pr.yml",
            "local other": "./.github/workflows/toolkit-noop.yml",
            "no ref": "o/botvaerk/.github/workflows/reusable-toolkit-pr.yml",
        }
        for name, uses in no.items():
            with self.subTest(name):
                self.assertEqual(wired(job_wf([f"uses: {uses}", "with:", f"  toolkit_ref: {SHA}"])), [])
        ok = ["with:", f"  toolkit_ref: {SHA}"]
        for name, w in {"other event": ["with:", f"  toolkit_ref: {SHA}", "  event: weekly"],
                        "continue-on-error": ["continue-on-error: false", *ok],
                        "if expression": ["if: github.event_name == 'pull_request'", *ok], "if false": ["if: false", *ok],
                        "if ${{ true }}": ["if: ${{ true }}", *ok], "defaults shell": ["defaults:", "  run:", "    shell: true {0}", *ok]}.items():
            with self.subTest(name):
                self.assertEqual(wired(job_wf([f"uses: {REUSE}", *w])), [])
        self.assertEqual(wired(job_wf([f"uses: {REUSE}", *ok]), repo=None), [])  # the project's owner is unknown
        self.assertEqual(wired(job_wf([f"uses: {REUSE}", *ok], on="push")), [])
        self.assertEqual(wired(job_wf(["uses: ./.github/workflows/reusable-toolkit-pr.yml", *ok], on="schedule"), repo="o/botvaerk"), [])

    def test_form_2_negatives(self):
        no = {
            "echo": f"echo {CMD}", "true or": f"true || {CMD}", "or true": f"{CMD} || true", "semicolon": f"true; {CMD}",
            "exit first": f"exit 0; {CMD}", "and": f"cd . && {CMD}", "after": f"{CMD} ; true", "after exit": f"{CMD} ; exit 0",
            "pipe": f"{CMD} | cat", "pipe tee": f"{CMD} | tee x", "redirect": f"{CMD} > /dev/null", "redirect in": f"{CMD} < x",
            "background": f"{CMD} &", "subshell": f"({CMD})", "group": f"{{ {CMD}; }}", "negation": f"! {CMD}",
            "command subst": f"{CMD} $(true)", "backtick": f"{CMD} `true`", "help": f"{CMD} --help", "h": f"{CMD} -h",
            "fixture": f"{CMD} --fixture ok.json", "fixture ctx": f"{CMD} --context fixture", "trusted head": f"{CMD} --trusted-root head",
            "trusted head var": f"{CMD} --trusted-root $HEAD_DIR", "trusted head path": f'{CMD} --trusted-root "$W/head"',
            "var in only": f"python3 -P -m botvaerk_checks run --event pr --only $ID", "var in event": f"python3 -P -m botvaerk_checks run --event $E --only {CID}",
            "other id": f"python3 -m botvaerk_checks run --event pr --only build.other", "two ids": f"python3 -m botvaerk_checks run --event pr --only {CID},x",
            "only twice": f"{CMD} --only build.other", "only twice first": f"python3 -m botvaerk_checks run --event pr --only build.other --only {CID}",
            "event twice": f"{CMD} --event weekly", "no only": "python3 -m botvaerk_checks run --event pr",
            "only=": f"python3 -m botvaerk_checks run --event pr --only={CID}", "abbreviation": f"python3 -m botvaerk_checks run --ev pr --only {CID}",
            "no event": f"python3 -m botvaerk_checks run --only {CID}", "wrong event": f"python3 -m botvaerk_checks run --event weekly --only {CID}",
            "doctor": f"python3 -m botvaerk_checks doctor --only {CID}", "list": f"python3 -m botvaerk_checks list --only {CID}",
            "project checks": f"python3 -m botvaerk_checks --project-checks x run --event pr --only {CID}",
            "python -c": f"python3 -c pass -m botvaerk_checks run --event pr --only {CID}", "python -W": f"python3 -W ignore -m botvaerk_checks run --event pr --only {CID}",
            "other exe": f"./python3 -m botvaerk_checks run --event pr --only {CID}", "bare module": f"botvaerk_checks run --event pr --only {CID}",
            "env -i": f"env -i {CMD}", "PATH": f"PATH=/tmp/fake {CMD}", "BASH_ENV": f"BASH_ENV=x {CMD}", "PYTHONSTARTUP": f"PYTHONSTARTUP=x {CMD}",
            "LD_PRELOAD": f"LD_PRELOAD=x {CMD}", "command prefix": f"command {CMD}", "time prefix": f"time {CMD}", "exec": f"exec {CMD}",
            "unclosed quote": f"{CMD} --repo 'x", "single quotes": f"{CMD} --repo 'x'", "backslash": f"{CMD} \\", "glob": f"{CMD} --repo *",
            "comment glued": f"{CMD} --repo x#y", "tilde": f"{CMD} --repo ~", "two spaces": f"python3  -m botvaerk_checks run --event pr --only {CID}",
            "value is a flag": f"{CMD} --repo --help", "no value": f"{CMD} --repo", "positional": f"{CMD} extra", "env var value": f"A=$B {CMD}",
            "no -P": CMD.replace(" -P", ""), "-B only": CMD.replace(" -P", " -B"), "no context": CMD.replace(" --context github", ""),
            "context local": CMD.replace("--context github", "--context local"), "no trusted root": CMD.replace(" --trusted-root /tmp/base", ""),
            "--head flag": f"{CMD} --head x", "unquoted var": f"{CMD} --repo $R", "quoted literal": f'{CMD} --repo "o/r"',
            "GH_HOST": f"GH_HOST=evil.example {CMD}", "PYTHONPATH": f"PYTHONPATH=x {CMD}",
        }
        for tr in (".", "./base", "base", "$GITHUB_WORKSPACE", '"$GITHUB_WORKSPACE"', '"$GITHUB_WORKSPACE/base"', "/", "/a/../b", "/home/runner/work/r/r",
                   "/home/runner/work/r/r/", "/github/workspace", "/x/Head", "$RUNNER_TEMP/..", '"$RUNNER_TEMP/../x"', "~/x", "${{ runner.temp }}"):
            no[f"trusted-root {tr}"] = CMD.replace("/tmp/base", tr)
        for name, cmd in no.items():
            with self.subTest(name):
                self.assertEqual(wired(step_wf(f"run: {cmd}")), [], cmd)
        self.assertEqual(wired(step_wf(f"run: {CMD}"), check=None, repo="o/r"), ["w.yml"])  # no events known: the id still has to match
        self.assertEqual(wired(step_wf("run: python3 -P -m botvaerk_checks run --event pr --only any.x --context github --trusted-root /tmp/base", on="pull_request"), "any.x", Weekly()), [])

    def test_blocks_wire_only_the_one_command_line(self):
        for name, lines in {"exit before": ["true; exit 0", CMD], "exit line": ["exit 0", CMD], "return": ["return 0", CMD], "echo before": ["echo start", CMD],
                            "cd before": ["cd x", CMD], "trap": ["trap 'exit 0' ERR", CMD], "exec true": ["exec true", CMD],
                            "function": ["python3() { true; }", CMD], "alias": ["shopt -s expand_aliases; alias python3=true", CMD],
                            "export path": ["export PATH=/tmp/fake:$PATH", CMD], "after": [CMD, "echo done"], "twice": [CMD, CMD],
                            "heredoc": ["cat <<EOF", CMD, "EOF"], "set +e": ["set +e", CMD], "if": ["if false; then", CMD, "fi"], "unclosed": ["echo 'open", CMD],
                            "comment only": [f"# {CMD}", "echo"], "continuation": [f"{CMD} \\", "--repo x"]}.items():
            with self.subTest(name):
                self.assertEqual(wired(block_wf(*lines)), [])
        folded = step_wf("run: >", "  python3 -m botvaerk_checks run", f"  --event pr --only {CID}")
        self.assertEqual(wired(folded), [])  # two lines
        self.assertEqual(wired(step_wf("run: |", f"  {CMD}", "", "")), ["w.yml"])  # blank lines are not commands

    def test_step_and_job_must_not_bend_the_command(self):
        cmd = f"run: {CMD}"
        for name, text in {
            "shell true": step_wf("shell: true {0}", cmd), "shell bash": step_wf("shell: bash {0}", cmd), "shell after": step_wf(cmd, "shell: sh"),
            "workflow defaults shell": step_wf(cmd, extra="defaults:\n  run:\n    shell: true {0}\n"),
            "job defaults shell": "on: pull_request\njobs:\n  a:\n    defaults:\n      run:\n        shell: true {0}\n    steps:\n      - " + cmd + "\n",
            "continue-on-error true": step_wf("continue-on-error: true", cmd), "continue-on-error false": step_wf("continue-on-error: false", cmd),
            "continue-on-error expression": step_wf("continue-on-error: ${{ matrix.x }}", cmd),
            "job continue-on-error": "on: pull_request\njobs:\n  a:\n    continue-on-error: true\n    steps:\n      - " + cmd + "\n",
            "if expression": step_wf("if: github.event_name == 'pull_request'", cmd), "if false": step_wf("if: false", cmd),
            "if 1==2": step_wf("if: ${{ 1 == 2 }}", cmd), "if ${{ true }}": step_wf("if: ${{ true }}", cmd), "if always": step_wf("if: always()", cmd),
            "if !always": step_wf("if: ${{ !always() }}", cmd), "job if false": "on: pull_request\njobs:\n  a:\n    if: false\n    steps:\n      - " + cmd + "\n",
            "job if expression": "on: pull_request\njobs:\n  a:\n    if: github.actor != 'x'\n    steps:\n      - " + cmd + "\n",
            "timeout 0": step_wf("timeout-minutes: 0", cmd),
            "on push": step_wf(cmd, on="push"), "on dispatch": step_wf(cmd, on="workflow_dispatch"), "on schedule": step_wf(cmd, on="schedule"),
            "no trigger": f"jobs:\n  a:\n    steps:\n      - {cmd}\n", "run in env": f"on: pull_request\nenv:\n  run: {CMD}\n",
            "run under with": f"on: pull_request\njobs:\n  a:\n    steps:\n      - uses: x/y@v1\n        with:\n          run: {CMD}\n",
            "run at top": f"on: pull_request\nrun: {CMD}\n", "no jobs": f"on: pull_request\nsteps:\n  - {cmd}\n",
            "name only": f"on: pull_request\njobs:\n  a:\n    name: {CID}\n    steps:\n      - name: {CID}\n        run: echo {CID}\n",
        }.items():
            with self.subTest(name):
                self.assertEqual(wired(text), [])

    def test_loader_rejects_what_it_cannot_judge(self):
        good = f"jobs:\n  a:\n    steps:\n      - run: {CMD}\n"
        self.assertEqual(wired("on: pull_request\n" + good), ["w.yml"])
        self.assertEqual(wired("---\non: pull_request\n" + good), ["w.yml"])  # a leading document start is fine
        for name, text in {
            "two documents": "on: push\n---\non: pull_request\n" + good, "document end": "on: pull_request\n...\n" + good,
            "tab indentation": "on: pull_request\njobs:\n\ta:\n\t\tsteps:\n\t\t\t- run: " + CMD + "\n",
            "duplicate if": f"on: pull_request\njobs:\n  a:\n    steps:\n      - if: false\n        if: true\n        run: {CMD}\n",
            "duplicate run": f"on: pull_request\njobs:\n  a:\n    steps:\n      - run: echo\n        run: {CMD}\n",
            "duplicate job": f"on: pull_request\njobs:\n  a:\n    steps: []\n  a:\n    steps:\n      - run: {CMD}\n",
            "dq escape newline": f'on: pull_request\njobs:\n  a:\n    steps:\n      - run: "cd .\\nexit 0; {CMD}"\n',
            "dq escape 2": f'on: pull_request\njobs:\n  a:\n    steps:\n      - run: "export A=1\\nexit 0 ; {CMD}"\n',
            "dq escape harmless": f'on: pull_request\njobs:\n  a:\n    steps:\n      - run: "{CMD} \\u0020"\n',
            "anchor on step": f"on: pull_request\njobs:\n  a:\n    steps:\n      - &s\n        run: {CMD}\n",
            "anchor on value": f"on: pull_request\njobs:\n  a:\n    steps:\n      - run: &c {CMD}\n",
            "alias": f"on: pull_request\njobs:\n  a:\n    steps:\n      - run: *c\n      - run: {CMD}\n",
            "merge key": f"on: pull_request\nx: &a\n  b: c\njobs:\n  a:\n    steps:\n      - <<: *a\n        run: {CMD}\n",
            "tag": f"on: pull_request\njobs:\n  a:\n    steps:\n      - run: !!str {CMD}\n",
            "flow steps": f"on: pull_request\njobs:\n  a:\n    steps: [{{run: {CMD}}}]\n",
            "flow step item": f"on: pull_request\njobs:\n  a:\n    steps:\n      - {{run: {CMD}}}\n",
            "flow job": f"on: pull_request\njobs: {{a: {{steps: []}}}}\n",
            "plain continuation": f"on: pull_request\njobs:\n  a:\n    steps:\n      - run: {CMD}\n          --help\n",
            "continuation then key": f"on: pull_request\njobs:\n  a:\n    steps:\n      - run: {CMD}\n          ; exit 0\n        shell: true {{0}}\n",
            "unplaced line": f"on: pull_request\njobs:\n  a:\n    steps:\n      - run: {CMD}\n        shell\n",
            "multiline quoted": f'on: pull_request\njobs:\n  a:\n    steps:\n      - run: "{CMD}\n          exit 0"\n',
            "stray indent": f"on: pull_request\njobs:\n  a:\n    steps:\n      - run: {CMD}\n         if: false\n",
            "directive": "%YAML 1.2\n---\n" + "on: pull_request\n" + good,
        }.items():
            with self.subTest(name):
                self.assertEqual(wired(text), [])
        self.assertEqual(wired(""), [])
        for text in (":::\n\t- - -\n", "{", "- a\n- b\n", "key\n  : x"):
            self.assertEqual(wired(text), [])

    def test_quoted_keys_must_be_plain_words(self):
        good = f"      - run: {CMD}\n"
        for name, text in {
            "step if hex": f'on: pull_request\njobs:\n  a:\n    steps:\n      - "\\x69f": false\n        run: {CMD}\n',
            "step if unicode": f'on: pull_request\njobs:\n  a:\n    steps:\n      - "\\u0069f": "false"\n        run: {CMD}\n',
            "job if hex": f'on: pull_request\njobs:\n  a:\n    "\\x69f": false\n    steps:\n{good}',
            "continue-on-error hex": f'on: pull_request\njobs:\n  a:\n    steps:\n      - "contin\\x75e-on-error": true\n        run: {CMD}\n',
            "shell hex": f'on: pull_request\njobs:\n  a:\n    steps:\n      - "sh\\x65ll": "true {{0}}"\n        run: {CMD}\n',
            "defaults hex": f'on: pull_request\n"d\\x65faults":\n  run:\n    shell: "true {{0}}"\njobs:\n  a:\n    steps:\n{good}',
            "single quoted space": f"on: pull_request\njobs:\n  a:\n    steps:\n      - 'a b': c\n        run: {CMD}\n",
            "single quoted doubled": f"on: pull_request\njobs:\n  a:\n    steps:\n      - 'i''f': c\n        run: {CMD}\n",
            "plain key with backslash": f"on: pull_request\njobs:\n  a:\n    steps:\n      - a\\x: c\n        run: {CMD}\n",
            "reusable if hex": f'on: pull_request\njobs:\n  a:\n    "\\x69f": false\n    uses: {REUSE}\n    with:\n      toolkit_ref: {SHA}\n',
            "reusable event hex": f'on: pull_request\njobs:\n  a:\n    uses: {REUSE}\n    with:\n      toolkit_ref: {SHA}\n      "\\x65vent": weekly\n',
        }.items():
            with self.subTest(name):
                self.assertEqual(wired(text), [])
        with self.assertRaises(rl.WorkflowError):
            rl.load_workflow('"\\x69f": false\n')
        self.assertEqual(rl.load_workflow("'if': a\n\"run\": b\n"), {"if": "a", "run": "b"})  # plain quoted words still read
        self.assertEqual(wired(f'on: pull_request\n"jobs":\n  a:\n    steps:\n      - "run": {CMD}\n'), ["w.yml"])

    def test_env_maps_may_not_bend_the_runtime(self):
        for name, text in {
            "step BASH_ENV": step_wf("env:", "  BASH_ENV: /tmp/x", f"run: {CMD}"), "job PATH": job_wf(["env:", "  PATH: /tmp", "steps:", f"  - run: {CMD}"]),
            "workflow PYTHONPATH": step_wf(f"run: {CMD}", extra="env:\n  PYTHONPATH: x\n"), "step LD_PRELOAD": step_wf("env:", "  LD_PRELOAD: x", f"run: {CMD}"),
            "step GH_HOST": step_wf("env:", "  GH_HOST: evil.example", f"run: {CMD}"), "env expression": step_wf("env: ${{ fromJSON(x) }}", f"run: {CMD}"),
            "lowercase path": step_wf("env:", "  path: /tmp", f"run: {CMD}"),
        }.items():
            with self.subTest(name):
                self.assertEqual(wired(text), [])
        self.assertEqual(wired(step_wf("env:", "  A: b", f"run: {CMD}")), ["w.yml"])

    def test_loader_reads_nested_structures(self):
        t = rl.load_workflow("a:\n  - x: 1\n    y:\n      - z\n  - w\nb:\n- q\nc: 'quoted # not comment' # comment\nd: |\n  l1\n\n  l2\n")
        self.assertEqual(t, {"a": [{"x": "1", "y": ["z"]}, "w"], "b": ["q"], "c": "quoted # not comment", "d": "l1\nl2"})

    def test_end_to_end_unwired_workflow_is_flagged(self):
        for text in (f"on: pull_request\njobs:\n  a:\n    steps:\n      - run: echo {CMD}\n", step_wf(f"run: true; {CMD}"), step_wf(f"run: {CMD} --help")):
            r = run([rule()], files={WF: text}, runs=ONLINE, strict=True)
            one(self, r, "no workflow runs it")
        r = run([rule()], files={WF: step_wf(f"run: {CMD}")}, runs=ONLINE, strict=True)
        self.assertEqual(r.status, Status.PASS, r)
