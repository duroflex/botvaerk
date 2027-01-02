# Unit tests of botvaerk_gate.merge_gate (independent QA for claude -> next).
# No network: the GitHub API is faked.
import base64
import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

from botvaerk_gate import merge_gate as mg

from .fake_gh import ApiError, FakeApi


def comment(body, n=1, at="2026-12-10T10:00:00Z", assoc="OWNER"):
    return {"id": n, "created_at": at, "body": body, "author_association": assoc}


ROW = "| AC1 | PASS | ran it, 3 passed |\n"


def report(verdict="PASS", qa="thread-qa | Opus 5", extra="", rows=ROW):
    return f"### QA report\n{rows}QA by: {qa}\nVerdict: {verdict}\n{extra}"


BUILT = "Built by: thread-build | Sonnet 5.5\n"


def serve_issue(a, n=1):
    """The issue the branch 'claude/feat-1-x' names: it must be readable, it has no plan and no criteria."""
    a.on("GET", f"repos/{{repo}}/issues/{n}/comments", [])
    a.on("GET", f"repos/{{repo}}/issues/{n}", {"body": ""})
    return a


class QaTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(mg.check_qa(BUILT, [comment(report())]), [])

    def test_a_role_tag_line_before_the_header_is_fine(self):
        self.assertEqual(mg.check_qa(BUILT, [comment("🔍 QA\n" + report())]), [])

    def test_prose_or_a_long_first_line_before_the_header_is_not_a_report(self):
        self.assertTrue(mg.check_qa(BUILT, [comment("x" * 60 + "\n" + report())]))
        self.assertTrue(mg.check_qa(BUILT, [comment("a\nb\n" + report())]))

    def test_a_strangers_later_pass_does_not_override_a_fail(self):
        for assoc in ("NONE", "CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR", None):
            fail = comment(report("FAIL"), 1, "2026-12-10T10:00:00Z")
            late = comment(report("PASS"), 2, "2026-12-10T11:00:00Z", assoc)
            self.assertTrue(mg.check_qa(BUILT, [fail, late]), assoc)
        self.assertEqual(mg.check_qa(BUILT, [comment(report("FAIL"), 1), comment(report("PASS"), 2, "2026-12-10T11:00:00Z", "MEMBER")]), [])

    def test_a_stranger_alone_is_no_report_and_no_built_by(self):
        self.assertTrue(mg.check_qa(BUILT, [comment(report(), assoc="NONE")]))
        self.assertTrue(mg.check_qa("", [comment(report()), comment(BUILT, 2, assoc="NONE")]))
        self.assertEqual(mg.check_qa("", [comment(report()), comment(BUILT, 2, assoc="COLLABORATOR")]), [])

    def test_no_report(self):
        self.assertTrue(mg.check_qa(BUILT, [comment("looks good")]))
        self.assertTrue(mg.check_qa(BUILT, []))

    def test_report_must_be_a_comment_not_the_body(self):
        self.assertTrue(mg.check_qa(BUILT + report(), []))

    def test_template_placeholder_and_other_verdicts_fail(self):
        for v in ("PASS | FAIL", "FAIL", "CONCERNS", "", "PASSED", "PASS FAIL"):
            with self.subTest(verdict=v):
                self.assertTrue(mg.check_qa(BUILT, [comment(report(v))]))

    def test_bold_verdict_passes(self):
        self.assertEqual(mg.check_qa(BUILT, [comment("### QA report\n" + ROW + "QA by: t | Opus 5\n**Verdict:** **PASS**\n")]), [])

    def test_overall_line_from_the_template_passes(self):
        t = "### QA report (#7)\n| AC1 | PASS | ok |\nOverall: PASS\nQA by: t | Opus 5\nReviewed head: abc\n"
        self.assertEqual(mg.check_qa(BUILT, [comment(t)]), [])
        self.assertEqual(mg.check_qa(BUILT, [comment(report())]), [])

    def test_overall_and_verdict_agreeing_pass_disagreeing_fail(self):
        self.assertEqual(mg.check_qa(BUILT, [comment(report(extra="Overall: PASS\n"))]), [])
        self.assertTrue(mg.check_qa(BUILT, [comment(report(extra="Overall: FAIL\n"))]))

    def test_overall_placeholder_or_fail_fails(self):
        for v in ("PASS | FAIL", "FAIL", "<PASS or FAIL, one word>"):
            body = f"### QA report\nQA by: t | Opus 5\nOverall: {v}\n"
            with self.subTest(verdict=v):
                self.assertTrue(mg.check_qa(BUILT, [comment(body)]))

    def test_no_verdict_line_fails(self):
        errs = mg.check_qa(BUILT, [comment("### QA report\nQA by: t | Opus 5\n")])
        self.assertTrue(any("Overall" in e and "Verdict" in e for e in errs))

    def test_two_verdict_lines_fail(self):
        self.assertTrue(mg.check_qa(BUILT, [comment(report("PASS", extra="Verdict: FAIL\n"))]))

    def test_only_the_latest_report_counts(self):
        old_pass = comment(report("PASS"), 1, "2026-12-10T10:00:00Z")
        new_fail = comment(report("FAIL"), 2, "2026-12-10T11:00:00Z")
        self.assertTrue(mg.check_qa(BUILT, [old_pass, new_fail]))
        self.assertTrue(mg.check_qa(BUILT, [new_fail, old_pass]))   # order of the list does not matter
        old_fail = comment(report("FAIL"), 1, "2026-12-10T10:00:00Z")
        new_pass = comment(report("PASS"), 2, "2026-12-10T11:00:00Z")
        self.assertEqual(mg.check_qa(BUILT, [new_pass, old_fail]), [])

    def test_same_model_fails(self):
        for qa in ("t | Sonnet 5.5", "t | claude-sonnet-5.5", "t | SONNET55"):
            with self.subTest(qa=qa):
                errs = mg.check_qa(BUILT, [comment(report(qa=qa))])
                self.assertTrue(any("build model" in e for e in errs))

    def test_missing_or_placeholder_qa_by_fails(self):
        self.assertTrue(mg.check_qa(BUILT, [comment("### QA report\nVerdict: PASS\n")]))
        self.assertTrue(mg.check_qa(BUILT, [comment(report(qa="<thread> | <model>"))]))

    def test_built_by_missing_fails_and_can_come_from_a_comment(self):
        self.assertTrue(any("Built by" in e for e in mg.check_qa("no line", [comment(report())])))
        self.assertEqual(mg.check_qa("", [comment("Built by: a | Sonnet 5.5", 1), comment(report(), 2)]), [])
        self.assertTrue(mg.check_qa(BUILT.replace("thread-build | Sonnet 5.5", "<thread> | <model>"), [comment(report())]))

    def test_built_by_in_the_report_itself_is_not_trusted(self):
        self.assertTrue(mg.check_qa("", [comment(report(extra="Built by: x | Gemini\n"))]))


class AcRowsTest(unittest.TestCase):
    """The per-criterion rows of validate.qa-report are required at merge time too (#296)."""
    PLAN = {"body": "## Test plan\nAC1: unit\nAC2: e2e\n"}

    def check(self, rows, **kw):
        return mg.check_qa(BUILT, [comment(report(rows=rows))], **kw)

    def test_pass_verdict_without_rows_fails_and_says_what_to_add(self):
        errs = self.check("")
        self.assertEqual(len(errs), 1)
        self.assertIn("| AC1 | PASS | <pasted real output> |", errs[0])

    def test_rows_need_real_evidence_and_no_fail(self):
        for row in ("| AC1 | PASS | |\n", "| AC1 | PASS | <pasted output> |\n", "| AC1 | PASS | TBD |\n",
                    "| AC1 | FAIL | 1 failed |\n", ROW + "| AC2 | PASS | |\n"):
            with self.subTest(row=row):
                self.assertTrue(self.check(row))
        self.assertEqual(self.check("AC1: PASS - ran it, 3 passed\n"), [])

    def test_every_criterion_of_the_plan_needs_a_row(self):
        errs = self.check(ROW, issue=self.PLAN)
        self.assertEqual(len(errs), 1)
        self.assertIn("AC2", errs[0])
        self.assertEqual(self.check(ROW + "| AC2 | PASS | clicked through, saved |\n", issue=self.PLAN), [])

    def test_plan_from_a_trusted_comment_only(self):
        plan = "## Test plan\nAC1: unit\nAC2: e2e\n"
        self.assertTrue(self.check(ROW, issue={"body": ""}, issue_comments=[comment(plan, 3)]))
        self.assertEqual(self.check(ROW, issue={"body": ""}, issue_comments=[comment(plan, 3, assoc="NONE")]), [])

    def test_two_rows_for_one_criterion_are_refused(self):
        for rows in ("| AC1 | FAIL | 1 failed |\n" + ROW, ROW + ROW, "AC1: FAIL - broke\n" + ROW):
            with self.subTest(rows=rows):
                self.assertIn("2 rows for AC1", " ".join(self.check(rows)))
        self.assertIn("AC1 is FAIL", " ".join(self.check("| AC1 | FAIL | 1 failed |\n" + ROW)))

    def test_a_row_outside_the_plan_is_refused(self):
        both = ROW + "| AC2 | PASS | saved |\n"
        for extra in ("| AC9 | FAIL | broken |\n", "| AC9 | PASS | ok |\n", "| AC1a | FAIL | broken |\n",
                      "| `AC9` | FAIL | broken |\n", "AC9 | broken | x\n"):
            with self.subTest(extra=extra):
                errs = " ".join(self.check(both + extra, issue=self.PLAN))
                self.assertIn("not in the test plan", errs)

    def test_criteria_without_a_usable_plan_need_a_row_each(self):
        criteria = "## Acceptance criteria\n- AC1: it works\n- AC2: it fails safely\n"
        both = ROW + "| AC2 | PASS | saved |\n"
        for plan in ("", "## Test plan\nmanual\n", "Test plan: by hand\n"):
            with self.subTest(plan=plan):
                issue = {"body": criteria + plan}
                self.assertIn("AC2", " ".join(self.check(ROW, issue=issue)))
                self.assertIn("AC77", " ".join(self.check(both + "| AC77 | PASS | ok |\n", issue=issue)))
                self.assertEqual(self.check(both, issue=issue), [])

    def test_a_criterion_the_plan_left_out_needs_a_row_too(self):
        issue = {"body": "## Acceptance criteria\nAC1: a\nAC2: b\n## Test plan\nAC1: unit\n"}
        self.assertIn("no PASS/FAIL verdict for AC2", " ".join(self.check(ROW, issue=issue)))
        self.assertEqual(self.check(ROW + "| AC2 | PASS | saved |\n", issue=issue), [])

    def test_checkbox_criteria_need_a_row_each(self):
        for box in ("[ ]", "[x]", "[X]"):
            with self.subTest(box=box):
                issue = {"body": f"## Acceptance criteria\n- {box} AC1: a\n- {box} **AC2**: b\n"}
                self.assertIn("no PASS/FAIL verdict for AC2", " ".join(self.check(ROW, issue=issue)))
                self.assertEqual(self.check(ROW + "| AC2 | PASS | saved |\n", issue=issue), [])

    def test_the_result_is_exactly_pass_or_fail(self):
        for row in ("| AC1 | PASS / FAIL | ran |\n", "| AC1 | PASS (partly) | ran |\n", "| AC1 | PASSED | ran |\n",
                    "| AC1 | | ran |\n", "| AC1 |\n", "AC1 | PASS / FAIL | ran\n", "AC1: PASS / FAIL\n",
                    "AC1: PASS | FAIL\n", "AC1: PASS (partly) - ran\n", "AC1: PASS-ish - ran\n"):
            with self.subTest(row=row):
                self.assertIn("exactly PASS or FAIL", " ".join(self.check(row)))
        for row in ("| AC1 | **PASS** | ran |\n", "| **AC1** | `PASS` | ran |\n", "| AC1 (login) | pass | ran |\n",
                    "AC1 | PASS | ran\n", "- AC1: **PASS** - ran\n", "**AC1:** PASS: ran\n", "AC1: PASS | ran\n"):
            with self.subTest(row=row):
                self.assertEqual(self.check(row), [])

    def test_prose_about_a_criterion_is_not_a_row(self):
        self.assertEqual(self.check("- AC1: a report with a missing row fails.\n" + ROW), [])


class LinkedIssueTest(unittest.TestCase):
    def api(self, issue, head="claude/fix-9-x", body=BUILT):
        a = FakeApi()
        a.on("GET", "repos/{repo}/pulls/5", {"head": {"ref": head, "sha": "abc1234" + "0" * 33}, "base": {"ref": "main"}, "body": body})
        a.on("GET", "repos/{repo}/issues/5/comments", [comment(report(extra="Reviewed head: abc1234\n"))])
        a.on("GET", "repos/{repo}/issues/9/comments", [])
        a.on("GET", "repos/{repo}/issues/9", issue)
        return a

    def run_gate(self, api):
        out = []
        return mg.run(api, 5, out.append, qa_bases=("main",)), "\n".join(out)

    def test_the_plan_of_the_linked_issue_is_read(self):
        plan = {"body": "## Test plan\nAC1: unit\nAC2: e2e\n"}
        for head, body in (("claude/fix-9-x", BUILT), ("claude/x", BUILT + "Closes #9")):
            code, out = self.run_gate(self.api(plan, head, body))
            self.assertEqual(code, 1, out)
            self.assertIn("AC2", out)

    def test_an_unreadable_issue_fails_closed_404_too(self):
        for status in (403, 404, 500):
            with self.subTest(status=status):
                code, out = self.run_gate(self.api(ApiError(status, "nope")))
                self.assertEqual(code, 1, out)
                self.assertIn("issues: read", out)

    def test_a_pr_that_names_no_issue_reads_none(self):
        api = self.api(ApiError(404, "Not Found"), head="claude/x")
        self.assertEqual(self.run_gate(api)[0], 0)


class GatesTest(unittest.TestCase):
    def test_claude_to_main_needs_qa(self):
        g = mg.evaluate("claude/feat-1-x", "main", BUILT, [])
        self.assertEqual(g[0][0], "independent-qa")
        self.assertTrue(g[0][1])
        g = mg.evaluate("claude/feat-1-x", "main", BUILT, [comment(report())])
        self.assertEqual(g, [("independent-qa", [])])
        self.assertEqual(mg.evaluate("claude/feat-1-x", "main-test/1", BUILT, []), [])

    def test_other_pairs_have_no_extra_gate(self):
        for h, b in (("docs-site", "main"), ("dependabot/pip/x", "main"), ("main", "docs-site"), ("claude/x", "docs-site"),
                     ("claude/x", "batch/7-x")):
            with self.subTest(h=h, b=b):
                self.assertEqual(mg.evaluate(h, b, "", []), [])


class FreshTest(unittest.TestCase):
    HEAD = "abc1234def5678abc1234def5678abc1234def56"

    def rep(self, line):
        return [comment(report(extra=line))]

    def test_match_prefix_and_full(self):
        for seen in ("abc1234", "ABC1234DEF", self.HEAD, "`abc1234`"):
            self.assertEqual(mg.check_qa(BUILT, self.rep(f"Reviewed head: {seen}\n"), self.HEAD), [], seen)

    def test_mismatch_names_both(self):
        errs = mg.check_qa(BUILT, self.rep("Reviewed head: 1111111\n"), self.HEAD)
        self.assertEqual(errs, ["QA report reviewed 1111111, PR head is abc1234: re-run QA"])

    def test_missing_line(self):
        errs = mg.check_qa(BUILT, [comment(report())], self.HEAD)
        self.assertTrue(any("no 'Reviewed head" in e and "re-run QA" in e for e in errs))

    def test_short_or_invalid_sha(self):
        for seen in ("abc123", "abc", "xyz1234", "<sha>", "main"):
            self.assertTrue(mg.check_qa(BUILT, self.rep(f"Reviewed head: {seen}\n"), self.HEAD), seen)

    def test_latest_report_counts(self):
        old = comment(report(extra=f"Reviewed head: {self.HEAD[:7]}\n"), 1, "2026-12-10T10:00:00Z")
        new = comment(report(extra="Reviewed head: 2222222\n"), 2, "2026-12-10T11:00:00Z")
        self.assertTrue(mg.check_qa(BUILT, [old, new], self.HEAD))

    def test_without_head_sha_not_checked(self):
        self.assertEqual(mg.check_qa(BUILT, [comment(report())]), [])

    def test_evaluate_and_run_pass_the_head(self):
        c = self.rep("Reviewed head: 1111111\n")
        self.assertTrue(mg.evaluate("claude/feat-1-x", "main", BUILT, c, head_sha=self.HEAD)[0][1])
        a = FakeApi()
        a.on("GET", "repos/{repo}/pulls/5", {"head": {"ref": "claude/feat-1-x", "sha": self.HEAD}, "base": {"ref": "main"}, "body": BUILT})
        a.on("GET", "repos/{repo}/issues/5/comments", c)
        serve_issue(a)
        self.assertEqual(mg.run(a, 5, lambda _: None), 1)
        a.first("GET", "repos/{repo}/issues/5/comments", self.rep("Reviewed head: abc1234\n"))
        self.assertEqual(mg.run(a, 5, lambda _: None), 0)


class RunTest(unittest.TestCase):
    def pr_api(self, head, base, comments=(), body=BUILT):
        a = FakeApi()
        a.on("GET", "repos/{repo}/pulls/5", {"head": {"ref": head, "sha": "abc1234" * 5}, "base": {"ref": base}, "body": body})
        a.on("GET", "repos/{repo}/issues/5/comments", list(comments))
        return serve_issue(a)

    def test_exit_codes(self):
        out = []
        self.assertEqual(mg.run(self.pr_api("claude/feat-1-x", "main", [comment(report(extra="Reviewed head: abc1234\n"))]), 5, out.append), 0)
        self.assertEqual(mg.run(self.pr_api("claude/feat-1-x", "main", []), 5, out.append), 1)
        self.assertEqual(mg.run(self.pr_api("docs-site", "main"), 5, out.append), 0)
        self.assertIn("[FAIL] independent-qa", out[1])

    def test_unreadable_pr_fails_closed(self):
        out = []
        self.assertEqual(mg.run(FakeApi(), 5, out.append), 1)
        self.assertIn("failing closed", out[0])


class SwitchesTest(unittest.TestCase):
    def test_qa_gate_can_be_switched_off(self):
        self.assertEqual(mg.evaluate("claude/feat-1-x", "main", BUILT, [], require_qa=False), [])

    def test_unsafe_head_does_not_match_globs(self):
        for h, b in (("xclaude/a", "main"), ("claude/a", "xmain")):
            self.assertEqual(mg.evaluate(h, b, BUILT, []), [], (h, b))


class QaBasesTest(unittest.TestCase):
    def test_default_is_main_only(self):
        self.assertEqual([g for g, _ in mg.evaluate("claude/feat-1-x", "main", BUILT, [])], ["independent-qa"])
        self.assertEqual(mg.evaluate("claude/feat-1-x", "docs-site", BUILT, []), [])

    def test_trunk_base_needs_qa_when_listed(self):
        gates = mg.evaluate("claude/feat-1-x", "main", BUILT, [], qa_bases=("main",))
        self.assertEqual([g for g, _ in gates], ["independent-qa"])
        self.assertTrue(gates[0][1])  # no report: problems
        ok = mg.evaluate("claude/feat-1-x", "main", BUILT, [comment(report())], qa_bases=("main",))
        self.assertEqual(ok, [("independent-qa", [])])

    def test_listed_bases_only_and_other_heads_untouched(self):
        self.assertEqual(mg.evaluate("claude/feat-1-x", "docs-site", BUILT, [], qa_bases=("main",)), [])
        self.assertEqual(mg.evaluate("docs-site", "main", BUILT, [], qa_bases=("main",)), [])
        self.assertEqual(mg.evaluate("claude/feat-1-x", "main", BUILT, [], require_qa=False, qa_bases=("main",)), [])

    def test_cli_qa_base_repeatable_and_validated(self):
        a = FakeApi()
        a.on("GET", "repos/{repo}/pulls/5", {"head": {"ref": "claude/feat-1-x", "sha": "abc1234"}, "base": {"ref": "main"}, "body": ""})
        a.on("GET", "repos/{repo}/issues/5/comments", [])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(mg.main(["--pr", "5"], api=a), 1)
            self.assertEqual(mg.main(["--pr", "5", "--qa-base", "docs-site"], api=a), 0)
            self.assertEqual(mg.main(["--pr", "5", "--qa-base", "docs-site", "--qa-base", "main"], api=a), 1)
        for bad in ("a b", "../x", "-x", "main;id", "a..b", "$(x)", "", "x/"):
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(mg.main(["--pr", "5", f"--qa-base={bad}"], api=a), 2, bad)
        for good in ("main", "docs-site", "release/1.2", "trunk_1"):
            self.assertTrue(mg.valid_base(good), good)
        for bad in ("a//b", "a/.b", "/a", "a/", "a.lock", "a.lock/b", "a."):
            self.assertFalse(mg.valid_base(bad), bad)

    def test_a_plain_string_is_one_base_not_a_substring_match(self):
        self.assertEqual(mg.evaluate("claude/feat-1-x", "ma", BUILT, [], qa_bases="main"), [])
        self.assertEqual([g for g, _ in mg.evaluate("claude/feat-1-x", "main", BUILT, [], qa_bases="main")], ["independent-qa"])

    def test_export_always_drops_merge_gate_key(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "c.json")
            with open(p, "w") as f:
                json.dump({"owner": "o", "merge_gate": {"qa_bases": ["main"]}}, f)
            self.assertEqual(mg.export_trusted_root(p, d), {"owner": "o"})


class WorkflowQaBasesTest(unittest.TestCase):
    """Runs the QA step's script of reusable-merge-gate.yml; a python3 shim records the arguments of the gate."""
    SHIM = ('#!/bin/sh\nif [ "$1" = -m ] && [ "$3" != --help ]; then echo "$*" > "$ARGS"; exit 0; fi\n'
            'exec "$REAL" "$@"\n')

    def gate_args(self, config):
        root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
        with open(os.path.join(root, ".github", "workflows", "reusable-merge-gate.yml"), encoding="utf-8") as f:
            step = f.read().split("- name: Independent QA")[1].split("        run: |\n")[1]
        script = textwrap.dedent(step)
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "base", ".botvaerk"))
            with open(os.path.join(d, "base", ".botvaerk", "config.json"), "w") as f:
                json.dump(config, f)
            shim = os.path.join(d, "python3")
            with open(shim, "w") as f:
                f.write(self.SHIM)
            os.chmod(shim, 0o755)
            out = os.path.join(d, "args")
            env = {**os.environ, "PATH": d + os.pathsep + os.environ["PATH"], "REAL": sys.executable, "ARGS": out,
                   "PR": "5", "REQUIRE_QA": "true", "PYTHONPATH": os.path.join(root, "toolkit")}
            subprocess.run(["bash", "-e", "-o", "pipefail", "-c", script], cwd=d, env=env, check=True)
            with open(out) as f:
                return f.read().split()

    def test_qa_base_is_always_passed_also_for_main(self):
        for config in ({}, {"merge_gate": {"qa_bases": ["main"]}}):
            self.assertEqual(self.gate_args(config)[-2:], ["--qa-base", "main"], config)

    def test_configured_bases_are_passed(self):
        self.assertEqual(self.gate_args({"merge_gate": {"qa_bases": ["a", "b"]}})[-4:], ["--qa-base", "a", "--qa-base", "b"])


class ExportTrustedRootTest(unittest.TestCase):
    CFG = {"owner": "o", "release_sources": {"x": 1}, "params": {"build.base-allowed": {"allowed_bases": []}}}

    def write(self, d, data):
        p = os.path.join(d, "c.json")
        with open(p, "w") as f:
            json.dump(data, f)
        return p

    def test_drops_only_the_named_keys(self):
        with tempfile.TemporaryDirectory() as d:
            p = self.write(d, self.CFG)
            data = mg.export_trusted_root(p, d, ["release_sources"])
            self.assertEqual(sorted(data), ["owner", "params"])
            with open(os.path.join(d, ".botvaerk", "config.json")) as f:
                self.assertEqual(json.load(f), data)
            self.assertIn("release_sources", mg.export_trusted_root(p, os.path.join(d, "n"), []))

    def test_the_dropped_key_is_absent_from_the_exported_file_and_the_engine_loads_it(self):
        from botvaerk_checks.config import Config
        with tempfile.TemporaryDirectory() as d:
            p = self.write(d, self.CFG)
            mg.export_trusted_root(p, d, ["release_sources"])
            exported = os.path.join(d, ".botvaerk", "config.json")
            with open(exported) as f:
                self.assertNotIn("release_sources", json.load(f))
            self.assertEqual(Config.load(exported).owner, "o")   # engines since #124 would also ignore the key; older ones need the drop

    def test_unreadable_missing_or_non_object_config_fails_closed(self):
        with tempfile.TemporaryDirectory() as d:
            bad = os.path.join(d, "c.json")
            with open(bad, "w") as f:
                f.write("[1]")
            with self.assertRaises(ValueError):
                mg.export_trusted_root(bad, d)
            with self.assertRaises(OSError):
                mg.export_trusted_root(os.path.join(d, "nope.json"), d)
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(mg.main(["--export-trusted-root", d, "--config", bad]), 1)
                self.assertEqual(mg.main(["--export-trusted-root", d, "--config", os.path.join(d, "nope.json")]), 1)
            self.assertIn("BASE commit", err.getvalue())
            self.assertFalse(os.path.exists(os.path.join(d, ".botvaerk")))

    def test_bad_drop_key_is_refused(self):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(mg.main(["--export-trusted-root", d, "--drop-key", "a b;c"]), 2)

    def test_base_allowed_judges_with_the_exported_rules(self):
        from botvaerk_checks.api import Status
        from botvaerk_checks.checks.build_base_allowed import BaseAllowed
        from botvaerk_checks.context.fixture import FixtureContext
        rules = [{"head": "claude/*", "bases": ["docs-site"]}, {"head": "docs-site", "bases": ["main"]}]
        cfg = dict(self.CFG, params={"build.base-allowed": {"allowed_bases": rules}})
        with tempfile.TemporaryDirectory() as d:
            mg.export_trusted_root(self.write(d, cfg), d, ["release_sources"])
            with open(os.path.join(d, ".botvaerk", "config.json")) as f:
                conf = json.load(f)
            for head, base, want in (("claude/feat-1-x", "docs-site", Status.PASS), ("claude/feat-1-x", "main", Status.FAIL),
                                     ("docs-site", "main", Status.PASS)):
                ctx = FixtureContext({"pr": {"head_ref": head, "base_ref": base, "user": "u", "body": ""}, "config": conf})
                self.assertEqual(BaseAllowed().run(ctx).status, want, (head, base))


class MainTest(unittest.TestCase):
    def test_main_runs_the_gate_and_honours_no_require_qa(self):
        a = FakeApi()
        a.on("GET", "repos/{repo}/pulls/5", {"head": {"ref": "claude/feat-1-x", "sha": "abc1234"}, "base": {"ref": "main"}, "body": ""})
        a.on("GET", "repos/{repo}/issues/5/comments", [])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(mg.main(["--pr", "5"], api=a), 1)
            self.assertEqual(mg.main(["--pr", "5", "--no-require-qa"], api=a), 0)


def sha(n):
    return f"{n:x}".ljust(40, "0")


def fcommit(n, *parents):
    return {"sha": sha(n), "parents": [{"sha": sha(p)} for p in parents]}


def pfile(name, *lines, hunk="@@ -1,2 +1,3 @@"):
    return {"filename": name, "status": "modified", "changes": len(lines), "patch": "\n".join([hunk, " ctx", *lines])}


class BaseMergeTest(unittest.TestCase):
    """History: base B1<-B2 (main moved); PR: R (reviewed) on B1; M = merge of B2 into R (head)."""
    R, M, B1, B2, X = 0xa1, 0xa2, 0xb1, 0xb2, 0xa3
    REV = sha(0xa1)[:7]

    BLOB, MODE = "1" * 40, "100644"

    def api(self, after=None, pr_head=None, pr_rev=None, files_rev=None, files_head=None, tree_rev=None, tree_head=None,
            status="ahead", total=None, mb_rev=None, mb_head=None, mtree_old=None, mtree_new=None, pr_commits=None):
        after = [fcommit(self.M, self.R, self.B2), fcommit(self.B2, self.B1)] if after is None else after
        pr_rev = [fcommit(self.R, self.B1)] if pr_rev is None else pr_rev
        pr_head = pr_rev + [fcommit(self.M, self.R, self.B2)] if pr_head is None else pr_head
        mine = [{"filename": "a.txt", "status": "modified", "changes": 1}]
        files_rev = mine if files_rev is None else files_rev
        files_head = mine if files_head is None else files_head
        tree = {"a.txt": (self.BLOB, self.MODE), "other.txt": ("9" * 40, self.MODE)}
        tree_rev = tree if tree_rev is None else tree_rev
        tree_head = tree if tree_head is None else tree_head
        mb_rev = sha(self.B1) if mb_rev is None else mb_rev
        mb_head = sha(self.B2) if mb_head is None else mb_head
        mtree_old = tree if mtree_old is None else mtree_old
        mtree_new = tree if mtree_new is None else mtree_new
        a = FakeApi()
        for n in (5, 7):
            a.on("GET", f"/repos/o/r/pulls/{n}/commits", [{"sha": c["sha"]} for c in pr_head] if pr_commits is None else pr_commits)
        serve_issue(a)
        a.on("GET", "/repos/o/r/git/ref/heads/main", {"ref": "refs/heads/main", "object": {"type": "commit", "sha": sha(self.B2)}})
        a.on("GET", f"/repos/o/r/compare/{sha(self.R)}...{sha(self.M)}", {"status": status, "commits": after, "files": [], "total_commits": total or len(after),
                                                                        "base_commit": {"sha": sha(self.R)}})
        a.on("GET", f"/repos/o/r/compare/{sha(self.B2)}...{sha(self.M)}", {"status": "ahead", "commits": pr_head, "files": files_head,
                                                                        "merge_base_commit": {"sha": mb_head}})
        a.on("GET", f"/repos/o/r/compare/{sha(self.B2)}...{sha(self.R)}", {"status": "ahead", "commits": pr_rev, "files": files_rev,
                                                                        "merge_base_commit": {"sha": mb_rev}})
        for c, t in ((self.B1, mtree_old), (self.B2, mtree_new), (self.R, tree_rev), (self.M, tree_head)):
            a.on("GET", f"/repos/o/r/git/trees/{sha(c)}?recursive=1",
                 {"truncated": False, "tree": [{"path": p, "sha": v[0], "mode": v[1], "type": "blob"} for p, v in t.items()]})
        return a

    def check(self, api):
        c = [comment(report(extra=f"Reviewed head: {self.REV}\n"))]
        return mg.check_qa(BUILT, c, sha(self.M), api, "main", 7)

    def test_base_merge_only_passes(self):
        self.assertEqual(self.check(self.api()), [])

    def test_hunk_offsets_from_the_base_move_do_not_matter(self):
        a = self.api(files_head=[{"filename": "a.txt", "status": "modified", "changes": 1, "patch": "@@ -40,2 +41,3 @@\n+x"}])
        self.assertEqual(self.check(a), [])

    def test_without_api_or_base_stays_stale(self):
        c = [comment(report(extra=f"Reviewed head: {self.REV}\n"))]
        self.assertEqual(mg.check_qa(BUILT, c, sha(self.M)), [f"QA report reviewed {self.REV}, PR head is {sha(self.M)[:7]}: re-run QA"])

    def test_extra_non_merge_commit_fails(self):
        x = fcommit(self.X, self.R)
        m = fcommit(self.M, self.X, self.B2)
        a = self.api(after=[x, m, fcommit(self.B2, self.B1)], pr_head=[fcommit(self.R, self.B1), x, m])
        errs = self.check(a)
        self.assertEqual(len(errs), 1)
        self.assertIn("re-run QA", errs[0])
        self.assertIn("not a merge", errs[0])

    def assertRefused(self, api, text="re-run QA"):
        errs = self.check(api)
        self.assertEqual(len(errs), 1)
        self.assertIn(text, errs[0])
        return errs[0]

    def test_merge_changing_the_pr_files_or_content_fails(self):
        mod = {"filename": "a.txt", "status": "modified", "changes": 1}
        self.assertRefused(self.api(files_head=[mod, {"filename": "b.txt", "status": "added", "changes": 1}]), "which files")
        self.assertRefused(self.api(files_head=[dict(mod, status="added")]), "which files")
        self.assertRefused(self.api(tree_head={"a.txt": ("2" * 40, self.MODE)}), "content or mode of a.txt")

    def test_bypass_moved_added_line_between_functions(self):
        # same +/- lines, different place: the blob differs (the old line-based key let this pass)
        rev = [{"filename": "auth.py", "status": "modified", "changes": 1, "patch": "@@ -10,3 +10,4 @@ def delete_user(u):\n+    require_admin()"}]
        head = [{"filename": "auth.py", "status": "modified", "changes": 1, "patch": "@@ -40,3 +40,4 @@ def list_users():\n+    require_admin()"}]
        a = self.api(files_rev=rev, files_head=head, tree_rev={"auth.py": ("a" * 40, self.MODE)}, tree_head={"auth.py": ("b" * 40, self.MODE)})
        self.assertRefused(a, "auth.py")

    def test_bypass_other_copy_of_a_removed_line_removed(self):
        rev = [{"filename": "gate.py", "status": "modified", "changes": 1, "patch": "@@ -5,3 +5,2 @@ def log():\n-    check_signature()"}]
        head = [{"filename": "gate.py", "status": "modified", "changes": 1, "patch": "@@ -80,3 +80,2 @@ def land():\n-    check_signature()"}]
        a = self.api(files_rev=rev, files_head=head, tree_rev={"gate.py": ("a" * 40, self.MODE)}, tree_head={"gate.py": ("b" * 40, self.MODE)})
        self.assertRefused(a, "gate.py")

    def test_bypass_binary_swap(self):
        f = [{"filename": "tool.whl", "status": "added", "changes": 0}]   # real compare: binary, changes 0, no patch
        a = self.api(files_rev=f, files_head=f, tree_rev={"tool.whl": ("1" * 40, self.MODE)}, tree_head={"tool.whl": ("2" * 40, self.MODE)})
        self.assertRefused(a, "tool.whl")
        same = self.api(files_rev=f, files_head=f, tree_rev={"tool.whl": ("1" * 40, self.MODE)}, tree_head={"tool.whl": ("1" * 40, self.MODE)})
        self.assertEqual(self.check(same), [])   # identical blob: fine, patch or not

    def test_bypass_mode_and_symlink_change(self):
        f = [{"filename": "run.sh", "status": "modified", "changes": 1}]
        for mode in ("100755", "120000"):
            a = self.api(files_rev=f, files_head=f, tree_rev={"run.sh": ("1" * 40, "100644")}, tree_head={"run.sh": ("1" * 40, mode)})
            self.assertRefused(a, "run.sh")

    def test_removed_file_must_stay_absent_and_rename_source_counts(self):
        rm = [{"filename": "old.txt", "status": "removed", "changes": 3}]
        self.assertEqual(self.check(self.api(files_rev=rm, files_head=rm, tree_rev={}, tree_head={})), [])
        back = {"old.txt": ("1" * 40, self.MODE)}
        self.assertRefused(self.api(files_rev=rm, files_head=rm, tree_rev=back, tree_head=back), "removed")
        ren = [{"filename": "b.txt", "previous_filename": "a.txt", "status": "renamed", "changes": 0}]
        self.assertRefused(self.api(files_rev=ren, files_head=ren, tree_rev={"b.txt": ("1" * 40, self.MODE)},
                                    tree_head={"b.txt": ("1" * 40, self.MODE), "a.txt": ("3" * 40, self.MODE)}), "a.txt")
        ren2 = [dict(ren[0], filename="c.txt")]
        self.assertRefused(self.api(files_rev=ren, files_head=ren2, tree_rev={}, tree_head={}), "which files")

    def test_tag_cannot_shadow_the_base_name(self):
        a = self.api()
        self.assertEqual(self.check(a), [])
        paths = [c[1] for c in a.calls]
        self.assertIn(f"/repos/o/r/git/ref/heads/main", paths)
        self.assertFalse([p for p in paths if "compare/main" in p or "...main" in p], paths)
        self.assertTrue(all(sha(self.B2) in p for p in paths if "compare/" in p and "...%s" % sha(self.M) in p and self.REV not in p))
        # a base that cannot be resolved to a commit sha fails closed (no bare-name fallback)
        a = self.api()
        a.first("GET", "/repos/o/r/git/ref/heads/main", ApiError(404, "no such branch"))
        self.assertRefused(a)

    def test_bypass_ours_merge_discards_a_base_change_to_a_pr_file(self):
        # base edited a.txt between the old and the new merge-base; the merge kept the reviewed a.txt, so reviewed == head blob
        mine = {"a.txt": (self.BLOB, self.MODE)}
        a = self.api(mtree_old={"a.txt": ("a" * 40, self.MODE)}, mtree_new={"a.txt": ("b" * 40, self.MODE)}, tree_rev=mine, tree_head=mine)
        self.assertIn("base changed a.txt since QA: re-run QA", self.assertRefused(a, "base changed a.txt"))
        # mode change, and a base that added or removed the file, count too
        self.assertRefused(self.api(mtree_old={"a.txt": ("a" * 40, "100644")}, mtree_new={"a.txt": ("a" * 40, "100755")}), "base changed a.txt")
        self.assertRefused(self.api(mtree_old={}, mtree_new={"a.txt": ("a" * 40, self.MODE)}), "base changed a.txt")
        self.assertRefused(self.api(mtree_old={"a.txt": ("a" * 40, self.MODE)}, mtree_new={}), "base changed a.txt")

    def test_base_changing_other_files_is_fine_and_same_merge_base_needs_no_trees(self):
        old = {"a.txt": ("a" * 40, self.MODE), "z.txt": ("1" * 40, self.MODE)}
        new = {"a.txt": ("a" * 40, self.MODE), "z.txt": ("2" * 40, self.MODE)}
        self.assertEqual(self.check(self.api(mtree_old=old, mtree_new=new)), [])
        a = self.api(mb_rev=sha(self.B2))
        self.assertEqual(self.check(a), [])
        self.assertFalse([c for c in a.calls if f"trees/{sha(self.B2)}" in c[1] or f"trees/{sha(self.B1)}" in c[1]])

    def test_merge_base_trees_fail_closed(self):
        a = self.api()
        a.first("GET", f"/repos/o/r/git/trees/{sha(self.B1)}?recursive=1", {"truncated": True, "tree": []})
        self.assertRefused(a, "truncated")
        self.assertRefused(self.api(mb_head=""), "merge-base")
        a = self.api()
        a.first("GET", f"/repos/o/r/git/trees/{sha(self.B2)}?recursive=1", ApiError(500, "boom"))
        self.assertRefused(a)

    def test_rename_source_is_checked_at_the_merge_bases(self):
        ren = [{"filename": "b.txt", "previous_filename": "a.txt", "status": "renamed", "changes": 0}]
        t = {"b.txt": ("1" * 40, self.MODE)}
        a = self.api(files_rev=ren, files_head=ren, tree_rev=t, tree_head=t,
                     mtree_old={"a.txt": ("1" * 40, self.MODE)}, mtree_new={"a.txt": ("2" * 40, self.MODE)})
        self.assertRefused(a, "base changed a.txt")

    def test_short_prefix_resolved_only_against_the_pr_commits(self):
        a = self.api()
        self.assertEqual(self.check(a), [])
        paths = [c[1] for c in a.calls]
        self.assertTrue([p for p in paths if "/pulls/7/commits" in p])
        self.assertFalse([p for p in paths if self.REV in p and sha(self.R) not in p], paths)   # the raw prefix reaches no API
        self.assertIn(f"/repos/o/r/compare/{sha(self.R)}...{sha(self.M)}?per_page=100&page=1", paths)
        # prefix of no PR commit (shadow branch pointing at an unreviewed commit) is refused
        self.assertRefused(self.api(pr_commits=[{"sha": sha(self.M)}, {"sha": sha(self.X)}]), "matches 0 commits")
        # two PR commits with the same prefix: ambiguous, refused
        twin = sha(self.R)[:7] + "f" * 33
        self.assertRefused(self.api(pr_commits=[{"sha": sha(self.R)}, {"sha": twin}, {"sha": sha(self.M)}]), "matches 2 commits")
        # case-insensitive match is accepted
        self.assertEqual(self.check(self.api(pr_commits=[{"sha": sha(self.R).upper()}, {"sha": sha(self.M)}])), [])

    def test_pr_commit_list_limits_and_missing_pr_number_fail_closed(self):
        big = [{"sha": sha(0x1000 + i)} for i in range(250)] + [{"sha": sha(self.R)}]
        pages = {1: big[:100], 2: big[100:200], 3: big[200:]}
        a = self.api()
        a.first("GET", "/repos/o/r/pulls/7/commits", lambda path, body: pages[int(path.rsplit("page=", 1)[1])])
        self.assertRefused(a, "PR commit list is truncated")
        c = [comment(report(extra=f"Reviewed head: {self.REV}\n"))]
        errs = mg.check_qa(BUILT, c, sha(self.M), self.api(), "main")   # no PR number
        self.assertEqual(len(errs), 1)
        self.assertIn("PR number", errs[0])

    def test_run_threads_the_pr_number(self):
        a = self.api()
        a.on("GET", "repos/o/r/pulls/7", {"head": {"ref": "claude/feat-1-x", "sha": sha(self.M)}, "base": {"ref": "main"}, "body": BUILT})
        a.first("GET", "repos/o/r/issues/7/comments", [comment(report(extra=f"Reviewed head: {self.REV}\n"))])
        out = []
        self.assertEqual(mg.run(a, 7, out.append, True, ("main",)), 0, out)
        self.assertTrue(a.made("GET", "/repos/o/r/pulls/7/commits"))

    def test_second_parent_not_on_base_fails(self):
        side = fcommit(0xc1, self.B1)   # a branch commit that is not on main
        m = fcommit(self.M, self.R, 0xc1)
        a = self.api(after=[m, side], pr_head=[fcommit(self.R, self.B1), m, side])
        errs = self.check(a)
        self.assertEqual(len(errs), 1)
        self.assertIn("not on main", errs[0])

    def test_api_error_and_truncation_fail_closed(self):
        self.assertTrue(self.check(FakeApi()))
        a = self.api()
        a.first("GET", f"/repos/o/r/compare/{sha(self.B2)}...{sha(self.R)}", ApiError(500, "boom"))
        self.assertTrue(self.check(a))
        self.assertTrue(self.check(self.api(total=300)))
        self.assertTrue(self.check(self.api(after=[fcommit(i + 1000, 1) for i in range(250)])))
        big = [pfile(f"f{i}.txt", "+x") for i in range(300)]
        self.assertTrue(self.check(self.api(files_rev=big, files_head=big)))
        cut = self.api()
        cut.first("GET", f"/repos/o/r/git/trees/{sha(self.M)}", {"truncated": True, "tree": []})
        self.assertTrue(self.check(cut))
        bad = self.api()
        bad.first("GET", "/repos/o/r/git/trees/", {"truncated": False})
        self.assertTrue(self.check(bad))

    def test_not_ahead_fails(self):
        self.assertTrue(self.check(self.api(status="diverged")))

    def test_run_uses_it(self):
        a = self.api()
        a.on("GET", "repos/{repo}/pulls/5", {"head": {"ref": "claude/feat-1-x", "sha": sha(self.M)}, "base": {"ref": "main"}, "body": BUILT})
        a.on("GET", "repos/{repo}/issues/5/comments", [comment(report(extra=f"Reviewed head: {self.REV}\n"))])
        self.assertEqual(mg.run(a, 5, lambda _: None, qa_bases=("main",)), 0)


def bsha(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def lines(**changed):
    """A 20-line file; lines(l2="x") replaces line 2."""
    return "".join(changed.get(f"l{i}", f"line {i}") + "\n" for i in range(1, 21)).encode()


class CleanMergeTest(unittest.TestCase):
    """#414: the base and the PR both changed a PR file. PR edits line 2, main edits line 18 (the same fixture unless said)."""
    PATH = ".github/workflows/pr-checks.yml"
    OLD, REVIEWED, MAIN = lines(), lines(l2="pr"), lines(l18="main")
    CLEAN = lines(l2="pr", l18="main")

    def run_gate(self, head=CLEAN, old=OLD, reviewed=REVIEWED, main=MAIN, modes=("100644",) * 4, status="modified",
                 mb_status="ahead", blob=None):
        base = BaseMergeTest()
        f = [{"filename": self.PATH, "status": status, "changes": 1}]
        entry = lambda data, mode: {} if data is None else {self.PATH: (bsha(data), mode)}
        a = base.api(files_rev=f, files_head=f, mtree_old=entry(old, modes[0]), tree_rev=entry(reviewed, modes[1]),
                     mtree_new=entry(main, modes[2]), tree_head=entry(head, modes[3]))
        a.on("GET", f"/repos/o/r/compare/{sha(base.B1)}...{sha(base.B2)}", {"status": mb_status, "commits": [], "files": []})
        for data in (old, reviewed, main):
            if data is not None:
                a.on("GET", f"/repos/o/r/git/blobs/{bsha(data)}",
                     blob or {"encoding": "base64", "content": base64.encodebytes(data).decode()})
        return base.check(a)

    def assertVoid(self, text="base changed " + PATH, **kw):
        errs = self.run_gate(**kw)
        self.assertEqual(len(errs), 1, errs)
        self.assertIn("re-run QA", errs[0])
        self.assertIn(text, errs[0])

    def test_ac1_clean_merge_keeps_the_pass(self):
        self.assertEqual(self.run_gate(), [])

    def test_ac2_one_extra_line_voids_the_pass(self):
        self.assertVoid(head=self.CLEAN + b"extra\n", text="not the clean merge")

    def test_ac2_any_other_result_voids_the_pass(self):
        for head in (self.REVIEWED, self.MAIN, self.OLD, lines(l2="pr", l18="main", l10="hand"),
                     self.CLEAN.replace(b"\n", b"\r\n"), self.CLEAN[:-1], None):
            with self.subTest(head=head):
                self.assertVoid(head=head)

    def test_ac2_a_conflict_resolution_voids_the_pass(self):
        main = lines(l2="main")
        for head in (self.REVIEWED, main, lines(l2="both"), lines(l2="pr\nmain")):
            with self.subTest(head=head):
                self.assertVoid(head=head, main=main, text="conflict")

    def test_same_change_on_both_sides_and_extra_base_change(self):
        main = lines(l2="pr", l18="main")
        self.assertEqual(self.run_gate(head=main, main=main), [])
        self.assertVoid(head=main + b"x\n", main=main)

    def test_modes_merge_like_content(self):
        x = "100755"
        self.assertEqual(self.run_gate(modes=("100644", "100644", x, x)), [])   # main made it executable
        self.assertEqual(self.run_gate(modes=("100644", x, "100644", x)), [])   # the PR did
        self.assertVoid(modes=("100644", "100644", "100644", x))                # the merge did
        self.assertVoid(modes=("100644", "100644", x, "100644"))                # the merge dropped main's
        for bad in ("120000", "160000"):
            self.assertVoid(modes=(bad,) * 4, text="not a regular file")

    def test_added_removed_renamed_and_binary_are_refused(self):
        self.assertVoid(old=None)
        self.assertVoid(main=None)
        for status in ("added", "renamed"):
            self.assertVoid(status=status)
        nul = lambda data: b"\0" + data
        self.assertVoid(old=nul(self.OLD), reviewed=nul(self.REVIEWED), main=nul(self.MAIN), head=nul(self.CLEAN), text="binary")

    def test_merge_base_must_move_forward(self):
        for status in ("diverged", "behind"):
            self.assertVoid(mb_status=status, text="does not descend")

    def test_bad_blob_answers_fail_closed(self):
        self.assertVoid(blob=ApiError(500, "boom"))
        self.assertVoid(blob={"encoding": "none", "content": ""})
        self.assertVoid(blob={"encoding": "base64", "content": base64.encodebytes(b"other").decode()}, text="does not match")
        with mock.patch.object(mg, "MERGE_BLOB_LIMIT", 10):
            self.assertVoid(text="too large")
        with mock.patch.object(mg.subprocess, "run", side_effect=FileNotFoundError("git")):
            self.assertVoid()

    def test_matches_a_real_git_merge(self):
        """The expected result is what `git merge` itself writes for the fixture."""
        with tempfile.TemporaryDirectory() as d:
            env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="t",
                       GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
            git = lambda *args: subprocess.run(["git", *args], cwd=d, env=env, check=True, capture_output=True)

            def commit(data):
                with open(os.path.join(d, "f"), "wb") as f:
                    f.write(data)
                git("add", "f")
                git("commit", "-qm", "c")
            git("init", "-q", "-b", "main")
            commit(self.OLD)
            git("checkout", "-qb", "pr")
            commit(self.REVIEWED)
            git("checkout", "-q", "main")
            commit(self.MAIN)
            git("checkout", "-q", "pr")
            git("merge", "-q", "--no-edit", "main")
            with open(os.path.join(d, "f"), "rb") as f:
                self.assertEqual(self.run_gate(head=f.read()), [])


class MultiBuilderTest(unittest.TestCase):
    TWO = "Built by: thread-build | Sonnet 5.5\nBuilt by: thread-adr | Opus 5.5\n"

    def errs(self, qa, extra_comments=()):
        return mg.check_qa(self.TWO, [comment(report(qa=qa))] + list(extra_comments))

    def test_qa_on_either_builder_model_fails(self):
        for qa in ("t | Sonnet 5.5", "t | Opus 5.5"):
            with self.subTest(qa=qa):
                self.assertTrue(any("build model" in e for e in self.errs(qa)))

    def test_qa_on_a_third_model_passes(self):
        self.assertEqual(self.errs("t | Haiku 4.5"), [])

    def test_a_trusted_comment_adds_a_builder(self):
        extra = [comment("Built by: other | Haiku 4.5", 2, "2026-12-10T09:00:00Z")]
        self.assertTrue(self.errs("t | Haiku 4.5", extra))

    def test_find_all_built_skips_placeholders_and_the_report(self):
        rep = comment(report(extra="Built by: x | Gemini\n"))
        found = mg.find_all_built("Built by: <thread> | <model>\nBuilt by: a | Opus 5.5\n", [rep], rep)
        self.assertEqual([m.group(2) for m in found], ["Opus 5.5"])


class FencedBuiltTest(unittest.TestCase):
    """A fenced example `Built by:` line is documentation, not a builder: it must not change who QA must differ from."""
    BODY = "Built by: thread-build | Opus 5.5\n\n```\nBuilt by: Example | Sonnet 5.5\n```\n~~~\nBuilt by: Other | Haiku 4.5\n~~~\n"

    def test_find_all_built_ignores_fenced_lines(self):
        rep = comment(report())
        found = mg.find_all_built(self.BODY, [rep], rep)
        self.assertEqual([m.group(2) for m in found], ["Opus 5.5"])
        found = mg.find_all_built("", [comment("```\nBuilt by: a | Sonnet 5.5\n```\nBuilt by: b | Opus 5.5\n", 2), rep], rep)
        self.assertEqual([m.group(2) for m in found], ["Opus 5.5"])

    def test_find_built_ignores_fenced_lines(self):
        rep = comment(report())
        m = mg.find_built("```\nBuilt by: a | Sonnet 5.5\n```\nBuilt by: b | Opus 5.5\n", [rep], rep)
        self.assertEqual(m.group(2), "Opus 5.5")

    def test_protected_landing_rejects_haiku_qa_with_fenced_sonnet_example(self):
        from botvaerk_merge import pr_rules as bot
        from botvaerk_gate import qa_model
        sha = "abcdef1234567"
        rep = comment(report(qa="thread-qa | Haiku 4.5", extra=f"Reviewed head: {sha}\n"))

        from botvaerk_forge.fake import FakeForge
        forge = FakeForge(comments={1: [rep]}, repo="o/r")
        pr = {"number": 1, "body": self.BODY, "head": {"sha": sha}}
        fails, _ = bot.protected_landing(forge, pr, {}, {}, True)
        self.assertTrue(any("too weak" in f and "builder was Opus" in f for f in fails), fails)
        # the same builders and QA through validate.qa-tier's rule agree
        self.assertIsNotNone(qa_model.deep_qa_problem("Haiku 4.5", ["Opus 5.5"]))
        self.assertIsNone(qa_model.deep_qa_problem("Sonnet 5.5", ["Opus 5.5"]))


if __name__ == "__main__":
    unittest.main()
