# Unit tests of botvaerk_gate.merge_gate (independent QA for claude -> next).
# No network: the GitHub API is faked.
import contextlib
import io
import json
import os
import tempfile
import unittest

from botvaerk_gate import merge_gate as mg

from .fake_gh import FakeApi


def comment(body, n=1, at="2026-12-10T10:00:00Z", assoc="OWNER"):
    return {"id": n, "created_at": at, "body": body, "author_association": assoc}


def report(verdict="PASS", qa="thread-qa | Opus 5", extra=""):
    return f"### QA report\nQA by: {qa}\nVerdict: {verdict}\n{extra}"


BUILT = "Built by: thread-build | Sonnet 5.5\n"


class QaTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(mg.check_qa(BUILT, [comment(report())]), [])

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
        self.assertEqual(mg.check_qa(BUILT, [comment("### QA report\nQA by: t | Opus 5\n**Verdict:** **PASS**\n")]), [])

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


class GatesTest(unittest.TestCase):
    def test_claude_to_next_needs_qa(self):
        g = mg.evaluate("claude/feat-1-x", "next", BUILT, [])
        self.assertEqual(g[0][0], "independent-qa")
        self.assertTrue(g[0][1])
        g = mg.evaluate("claude/feat-1-x", "next", BUILT, [comment(report())])
        self.assertEqual(g, [("independent-qa", [])])
        self.assertEqual(mg.evaluate("claude/feat-1-x", "next-test/1", BUILT, []), [])

    def test_other_pairs_have_no_extra_gate(self):
        for h, b in (("next", "main"), ("dependabot/pip/x", "main"), ("main", "next"), ("claude/x", "main"),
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
        self.assertTrue(mg.evaluate("claude/feat-1-x", "next", BUILT, c, head_sha=self.HEAD)[0][1])
        a = FakeApi()
        a.on("GET", "repos/{repo}/pulls/5", {"head": {"ref": "claude/feat-1-x", "sha": self.HEAD}, "base": {"ref": "next"}, "body": BUILT})
        a.on("GET", "repos/{repo}/issues/5/comments", c)
        self.assertEqual(mg.run(a, 5, lambda _: None), 1)
        a.first("GET", "repos/{repo}/issues/5/comments", self.rep("Reviewed head: abc1234\n"))
        self.assertEqual(mg.run(a, 5, lambda _: None), 0)


class RunTest(unittest.TestCase):
    def pr_api(self, head, base, comments=(), body=BUILT):
        a = FakeApi()
        a.on("GET", "repos/{repo}/pulls/5", {"head": {"ref": head, "sha": "abc1234" * 5}, "base": {"ref": base}, "body": body})
        a.on("GET", "repos/{repo}/issues/5/comments", list(comments))
        return a

    def test_exit_codes(self):
        out = []
        self.assertEqual(mg.run(self.pr_api("claude/feat-1-x", "next", [comment(report(extra="Reviewed head: abc1234\n"))]), 5, out.append), 0)
        self.assertEqual(mg.run(self.pr_api("claude/feat-1-x", "next", []), 5, out.append), 1)
        self.assertEqual(mg.run(self.pr_api("next", "main"), 5, out.append), 0)
        self.assertIn("[FAIL] independent-qa", out[1])

    def test_unreadable_pr_fails_closed(self):
        out = []
        self.assertEqual(mg.run(FakeApi(), 5, out.append), 1)
        self.assertIn("failing closed", out[0])


class SwitchesTest(unittest.TestCase):
    def test_qa_gate_can_be_switched_off(self):
        self.assertEqual(mg.evaluate("claude/feat-1-x", "next", BUILT, [], require_qa=False), [])

    def test_unsafe_head_does_not_match_globs(self):
        for h, b in (("xclaude/a", "next"), ("claude/a", "xnext")):
            self.assertEqual(mg.evaluate(h, b, BUILT, []), [], (h, b))


class QaBasesTest(unittest.TestCase):
    def test_default_is_next_only(self):
        self.assertEqual([g for g, _ in mg.evaluate("claude/feat-1-x", "next", BUILT, [])], ["independent-qa"])
        self.assertEqual(mg.evaluate("claude/feat-1-x", "main", BUILT, []), [])

    def test_trunk_base_needs_qa_when_listed(self):
        gates = mg.evaluate("claude/feat-1-x", "main", BUILT, [], qa_bases=("main",))
        self.assertEqual([g for g, _ in gates], ["independent-qa"])
        self.assertTrue(gates[0][1])  # no report: problems
        ok = mg.evaluate("claude/feat-1-x", "main", BUILT, [comment(report())], qa_bases=("main",))
        self.assertEqual(ok, [("independent-qa", [])])

    def test_listed_bases_only_and_other_heads_untouched(self):
        self.assertEqual(mg.evaluate("claude/feat-1-x", "next", BUILT, [], qa_bases=("main",)), [])
        self.assertEqual(mg.evaluate("next", "main", BUILT, [], qa_bases=("main",)), [])
        self.assertEqual(mg.evaluate("claude/feat-1-x", "main", BUILT, [], require_qa=False, qa_bases=("main",)), [])

    def test_cli_qa_base_repeatable_and_validated(self):
        a = FakeApi()
        a.on("GET", "repos/{repo}/pulls/5", {"head": {"ref": "claude/feat-1-x", "sha": "abc1234"}, "base": {"ref": "main"}, "body": ""})
        a.on("GET", "repos/{repo}/issues/5/comments", [])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(mg.main(["--pr", "5"], api=a), 0)
            self.assertEqual(mg.main(["--pr", "5", "--qa-base", "main"], api=a), 1)
            self.assertEqual(mg.main(["--pr", "5", "--qa-base", "next", "--qa-base", "main"], api=a), 1)
        for bad in ("a b", "../x", "-x", "main;id", "a..b", "$(x)", "", "x/"):
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(mg.main(["--pr", "5", f"--qa-base={bad}"], api=a), 2, bad)
        for good in ("main", "next", "release/1.2", "trunk_1"):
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
        rules = [{"head": "claude/*", "bases": ["next"]}, {"head": "next", "bases": ["main"]}]
        cfg = dict(self.CFG, params={"build.base-allowed": {"allowed_bases": rules}})
        with tempfile.TemporaryDirectory() as d:
            mg.export_trusted_root(self.write(d, cfg), d, ["release_sources"])
            with open(os.path.join(d, ".botvaerk", "config.json")) as f:
                conf = json.load(f)
            for head, base, want in (("claude/feat-1-x", "next", Status.PASS), ("claude/feat-1-x", "main", Status.FAIL),
                                     ("next", "main", Status.PASS)):
                ctx = FixtureContext({"pr": {"head_ref": head, "base_ref": base, "user": "u", "body": ""}, "config": conf})
                self.assertEqual(BaseAllowed().run(ctx).status, want, (head, base))


class MainTest(unittest.TestCase):
    def test_main_runs_the_gate_and_honours_no_require_qa(self):
        a = FakeApi()
        a.on("GET", "repos/{repo}/pulls/5", {"head": {"ref": "claude/feat-1-x", "sha": "abc1234"}, "base": {"ref": "next"}, "body": ""})
        a.on("GET", "repos/{repo}/issues/5/comments", [])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(mg.main(["--pr", "5"], api=a), 1)
            self.assertEqual(mg.main(["--pr", "5", "--no-require-qa"], api=a), 0)


if __name__ == "__main__":
    unittest.main()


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
        import botvaerk_merge_bot as bot
        from botvaerk_gate import qa_model
        sha = "abcdef1234567"
        rep = comment(report(qa="thread-qa | Haiku 4.5", extra=f"Reviewed head: {sha}\n"))

        class Api:
            repo = "o/r"

            def paged(self, path):
                return [rep]

        pr = {"number": 1, "body": self.BODY, "head": {"sha": sha}}
        fails, _ = bot.protected_landing(Api(), pr, {}, {}, True)
        self.assertTrue(any("too weak" in f and "builder was Opus" in f for f in fails), fails)
        # the same builders and QA through validate.qa-tier's rule agree
        self.assertIsNotNone(qa_model.deep_qa_problem("Haiku 4.5", ["Opus 5.5"]))
        self.assertIsNone(qa_model.deep_qa_problem("Sonnet 5.5", ["Opus 5.5"]))
