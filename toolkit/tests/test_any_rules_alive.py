import datetime
import json
import unittest

from botvaerk_checks import doctor, roles
from botvaerk_checks.api import Status
from botvaerk_checks.checks.any_rules_alive import RulesAlive
from botvaerk_checks.context.fixture import FixtureContext
from botvaerk_checks.lib import rules as rl
from botvaerk_checks.root import MemoryRoot

TODAY = datetime.date(2026, 12, 12)
RUN = "https://github.com/o/r/actions/runs/1"
ISSUE = "https://github.com/o/r/issues/5"


def rule(**over):
    r = {"id": "r1", "role": "qa", "decision": ISSUE, "enforced_by": {"check": "build.pr-size"},
         "evidence_run": RUN, "run_posted_at": ISSUE, "last_run": "2026-12-01", "max_age_days": 30}
    r.update(over)
    return {k: v for k, v in r.items() if v is not None}


def run(rules, tree=(), files=None, known=("build.pr-size",), config=None):
    text = rules if isinstance(rules, str) else json.dumps({"rules": rules})
    ctx = FixtureContext({"tree": list(tree), "files": {rl.PATH: text, **(files or {})}, "config": config or {}})
    return RulesAlive(today=TODAY, known_checks=lambda: known).run(ctx)


class AliveTest(unittest.TestCase):
    def test_alive_rule_passes(self):
        r = run([rule()])
        self.assertEqual((r.status, r.evidence), (Status.PASS, "1 rules"))

    def test_workflow_enforcement_passes_when_file_exists(self):
        r = run([rule(enforced_by={"workflow": ".github/workflows/x.yml"})], tree=[".github/workflows/x.yml"])
        self.assertEqual(r.status, Status.PASS)

    def test_project_check_found_in_project_checks_folder(self):
        r = run([rule(enforced_by={"check": "project.mine"})], tree=[".botvaerk/checks/mine.py"],
                files={".botvaerk/checks/mine.py": 'id = "project.mine"'})
        self.assertEqual(r.status, Status.PASS)


class FailureModeTest(unittest.TestCase):
    def only(self, r, flag_text):
        self.assertEqual(r.status, Status.FAIL)
        self.assertEqual(len(r.findings), 1, r.findings)
        self.assertIn(flag_text, r.findings[0])
        self.assertIn("[qa]", r.findings[0])
        return r

    def test_no_enforcement(self):
        for by in (None, {}, {"check": "  "}, "x"):
            with self.subTest(by=by):
                self.only(run([rule(enforced_by=by)]), "no enforcing check or workflow")

    def test_check_does_not_exist(self):
        self.only(run([rule(enforced_by={"check": "build.nope"})]), "check 'build.nope', which does not exist")

    def test_project_check_without_file_does_not_exist(self):
        self.only(run([rule(enforced_by={"check": "project.ghost"})]), "project.ghost")

    def test_workflow_does_not_exist(self):
        self.only(run([rule(enforced_by={"workflow": ".github/workflows/gone.yml"})]), "workflow '.github/workflows/gone.yml', which does not exist")

    def test_no_real_run_recorded(self):
        for over in ({"evidence_run": None}, {"last_run": None}, {"evidence_run": "not a link"}, {"last_run": "yesterday"}):
            with self.subTest(over=over):
                self.only(run([rule(**over)]), "no real run recorded")

    def test_last_run_too_old(self):
        self.only(run([rule(last_run="2026-10-01")]), "last ran 72 days ago, the limit is 30")

    def test_boundary_age_is_alive(self):
        self.assertEqual(run([rule(last_run="2026-11-12")]).status, Status.PASS)  # exactly 30 days

    def test_default_max_age_from_param_and_default(self):
        self.assertEqual(run([rule(max_age_days=None, last_run="2026-10-20")]).status, Status.FAIL)  # 53 > 30
        cfg = {"params": {"any.rules-alive": {"default_max_age_days": 90}}}
        self.assertEqual(run([rule(max_age_days=None, last_run="2026-10-20")], config=cfg).status, Status.PASS)

    def test_decided_rule_without_posted_run_link(self):
        self.only(run([rule(run_posted_at=None)]), "run link is not posted there")

    def test_undecided_rule_needs_no_posted_link(self):
        self.assertEqual(run([rule(decision=None, run_posted_at=None)]).status, Status.PASS)

    def test_flags_group_by_role_in_evidence(self):
        r = run([rule(), rule(id="r2", role="sre", enforced_by=None), rule(id="r3", role="sre", last_run="2020-01-01")])
        self.assertEqual(r.status, Status.FAIL)
        self.assertEqual(len(r.findings), 2)
        self.assertTrue(all(f.startswith("[sre]") for f in r.findings))
        self.assertIn("sre: 2 flagged (r2: no-enforcement, r3: stale-run)", r.evidence)


class FileProblemTest(unittest.TestCase):
    def test_missing_file_skips_with_reason(self):
        r = RulesAlive(today=TODAY).run(FixtureContext())
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])

    def test_bad_files_fail(self):
        cases = ["{nope", "[]", '{"rules": {}}', '{"rules": [1]}', '{"rules": [{"id": "a"}]}',
                 json.dumps({"rules": [rule(role="wizard")]}), json.dumps({"rules": [rule(extra=1)]}),
                 json.dumps({"rules": [rule(), rule()]}), '{"rules": [], "rules": []}']
        for text in cases:
            with self.subTest(text=text):
                self.assertEqual(run(text).status, Status.FAIL)


class LivenessTest(unittest.TestCase):
    def test_lines_cover_every_role_in_order(self):
        lines = roles.liveness({"qa": [("r1", "stale-run", "x")]})
        self.assertEqual(len(lines), len(roles.ROLES))
        self.assertIn("qa: 1 flagged (r1: stale-run)", lines)
        self.assertIn("flow: alive", lines)
        self.assertEqual([l.split(":")[0] for l in lines], [n for n, _ in roles.ROLES])

    def test_all_alive(self):
        self.assertTrue(all(l.endswith(": alive") for l in roles.liveness({})))


class DoctorLivenessTest(unittest.TestCase):
    def root(self, rules=None, extra=None):
        files = dict(extra or {})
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
        ok = doctor.check_role_liveness(self.root([rule(enforced_by={"workflow": ".github/workflows/a.yml"})], {".github/workflows/a.yml": "x"}), set(), TODAY)
        bad = doctor.check_role_liveness(self.root([rule(enforced_by={"workflow": ".github/workflows/a.yml"})]), set(), TODAY)
        self.assertEqual((ok.status, bad.status), (Status.PASS, Status.FAIL))

    def test_malformed_file_fails(self):
        self.assertEqual(doctor.check_role_liveness(self.root("{nope"), set(), TODAY).status, Status.FAIL)


if __name__ == "__main__":
    unittest.main()
