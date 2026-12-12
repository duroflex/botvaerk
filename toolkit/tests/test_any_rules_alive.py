import datetime
import json
import unittest

from botvaerk_checks import doctor, roles
from botvaerk_checks.api import Status
from botvaerk_checks.checks.any_rules_alive import RulesAlive, builtin_check_ids, rules_in_use
from botvaerk_checks.context.fixture import FixtureContext
from botvaerk_checks.lib import rules as rl
from botvaerk_checks.root import MemoryRoot, SplitRoot

TODAY = datetime.date(2026, 12, 12)
RUN = "https://github.com/o/r/actions/runs/1"
ISSUE = "https://github.com/o/r/issues/5"
WF = ".github/workflows/ci.yml"
WF_TEXT = "jobs:\n  x:\n    steps:\n      - run: python3 -m botvaerk_checks run --event pr --only build.pr-size\n"


def rule(**over):
    r = {"id": "r1", "role": "qa", "decision": ISSUE, "enforced_by": {"check": "build.pr-size"},
         "evidence_run": RUN, "run_posted_at": ISSUE, "last_run": "2026-12-01", "max_age_days": 30}
    r.update(over)
    return {k: v for k, v in r.items() if v is not None}


def run(rules, tree=(), files=None, known=("build.pr-size",), config=None, trusted=None, **extra):
    text = rules if isinstance(rules, str) else json.dumps({"rules": rules})
    all_files = {rl.PATH: text, WF: WF_TEXT, **(files or {})}
    data = {"tree": list(tree) or sorted(all_files), "files": all_files, "config": config or {}, **extra}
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
                                        WF: "run: x --only project.mine"},
                              "trusted_checks": {"project.mine": object()}})
        self.assertEqual(RulesAlive(today=TODAY).run(ctx).status, Status.PASS)

    def test_builtin_ids_used_without_registry_or_injection(self):
        self.assertIn("build.pr-size", builtin_check_ids())
        ctx = FixtureContext({"files": {rl.PATH: json.dumps({"rules": [rule()]}), WF: WF_TEXT}})
        self.assertEqual(RulesAlive(today=TODAY).run(ctx).status, Status.PASS)

    def test_injected_known_checks_may_be_a_dict(self):
        ctx = FixtureContext({"files": {rl.PATH: json.dumps({"rules": [rule()]}), WF: WF_TEXT}})
        self.assertEqual(RulesAlive(today=TODAY, known_checks=lambda: {"build.pr-size": None}).run(ctx).status, Status.PASS)

    def test_default_today_is_utc_today(self):
        ctx = FixtureContext({"files": {rl.PATH: json.dumps({"rules": [rule(last_run=rl.utc_today().isoformat())]}), WF: WF_TEXT}})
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

    def test_adr_found_in_base_or_head(self):
        adr = "docs/adr/0001-x.md"
        in_base = run([rule(decision=adr)], trusted={rl.PATH: json.dumps({"rules": [rule(decision=adr)]}), WF: WF_TEXT, adr: "x"})
        self.assertEqual(in_base.status, Status.PASS)
        in_head = run([rule(decision=adr)], files={adr: "x"}, trusted={rl.PATH: json.dumps({"rules": [rule(decision=adr)]}), WF: WF_TEXT})
        self.assertEqual(in_head.status, Status.PASS)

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
        self.assertIn("1 rules, read from the base commit; OFFLINE: run links checked by syntax only, not verified against GitHub; product-owner: alive; ux: alive; developer: alive; sre: alive; architect: alive; compliance: alive; qa: 2 flagged (", r.evidence)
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

    def test_quoted_event_and_continuation(self):
        c = WiringTest.C()
        self.assertEqual(rl.wired_workflows("x", c, {"w": "run: python3 -m botvaerk_checks run --event \"pr\""}), ["w"])
        self.assertEqual(rl.wired_workflows("x", c, {"w": "run: python3 -m botvaerk_checks run \\\n  --event pr"}), ["w"])
        self.assertEqual(rl.wired_workflows("x", c, {"w": "run: python3 -m botvaerk_checks run \\\n  --event pr \\\n  --only y"}), [])
        self.assertEqual(rl.wired_workflows("x", c, {"w": "run: python3 -m botvaerk_checks run \\\n--event pr"}), ["w"])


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
        ctx = FixtureContext({"files": {WF: WF_TEXT}, "trusted_files": {rl.PATH: self.good(), WF: WF_TEXT}})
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


class WiringTest(unittest.TestCase):
    class C:
        events = frozenset({"pr"})
        stage = "build"

    def wired(self, text, check=C()):
        return rl.wired_workflows("build.pr-size", check, {"w.yml": text})

    def test_id_in_workflow_counts(self):
        self.assertEqual(self.wired("run: x --only build.pr-size"), ["w.yml"])

    def test_id_only_in_a_comment_does_not_count(self):
        self.assertEqual(self.wired("# build.pr-size is great\nrun: echo"), [])
        self.assertEqual(self.wired("   # build.pr-size\n"), [])

    def test_runner_invocation_for_the_event_counts(self):
        self.assertEqual(self.wired("run: python3 -m botvaerk_checks run --event pr"), ["w.yml"])
        self.assertEqual(self.wired("run: python3 -m botvaerk_checks run --event pr --stage build"), ["w.yml"])
        self.assertEqual(self.wired("run: python3 -m botvaerk_checks run \\\n  --event pr"), ["w.yml"])
        self.assertEqual(self.wired("run: python3 -m botvaerk_checks --project-checks x run --event=pr"), ["w.yml"])
        self.assertEqual(self.wired("run: python3 -m botvaerk_checks run --event 'pr'"), ["w.yml"])

    def test_runner_invocation_that_cannot_reach_the_check(self):
        self.assertEqual(self.wired("run: python3 -m botvaerk_checks run --event weekly"), [])
        self.assertEqual(self.wired("run: python3 -m botvaerk_checks run --event pr --stage ready"), [])
        self.assertEqual(self.wired("run: python3 -m botvaerk_checks run --event pr --only build.other"), [])
        self.assertEqual(self.wired("run: python3 -m botvaerk_checks list"), [])
        self.assertEqual(self.wired("run: python3 -m botvaerk_checks run --event pr", check=None), [])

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
        self.assertIsNone(_verifier(object()))
        self.assertIsNone(_verifier(FixtureContext()))
        self.assertIsNotNone(_verifier(FixtureContext({"runs": {}})))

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


if __name__ == "__main__":
    unittest.main()
