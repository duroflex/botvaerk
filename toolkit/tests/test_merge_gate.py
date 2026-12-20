# Unit tests of botvaerk_gate.merge_gate (independent QA for claude -> next).
# No network: the GitHub API is faked.
import contextlib
import io
import json
import os
import tempfile
import unittest

from botvaerk_gate import merge_gate as mg

from .fake_gh import ApiError, FakeApi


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

    def api(self, after=None, pr_head=None, pr_rev=None, files_rev=None, files_head=None, status="ahead", total=None):
        after = [fcommit(self.M, self.R, self.B2), fcommit(self.B2, self.B1)] if after is None else after
        pr_rev = [fcommit(self.R, self.B1)] if pr_rev is None else pr_rev
        pr_head = pr_rev + [fcommit(self.M, self.R, self.B2)] if pr_head is None else pr_head
        mine = [pfile("a.txt", "+hello")]
        files_rev = mine if files_rev is None else files_rev
        files_head = mine if files_head is None else files_head
        a = FakeApi()
        a.on("GET", f"/repos/o/r/compare/{self.REV}...{sha(self.M)}", {"status": status, "commits": after, "files": [], "total_commits": total or len(after)})
        a.on("GET", f"/repos/o/r/compare/main...{sha(self.M)}", {"status": "ahead", "commits": pr_head, "files": files_head})
        a.on("GET", f"/repos/o/r/compare/main...{self.REV}", {"status": "ahead", "commits": pr_rev, "files": files_rev})
        return a

    def check(self, api):
        c = [comment(report(extra=f"Reviewed head: {self.REV}\n"))]
        return mg.check_qa(BUILT, c, sha(self.M), api, "main")

    def test_base_merge_only_passes(self):
        self.assertEqual(self.check(self.api()), [])

    def test_hunk_offsets_from_the_base_move_do_not_matter(self):
        a = self.api(files_head=[pfile("a.txt", "+hello", hunk="@@ -40,2 +41,3 @@")])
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

    def test_merge_changing_the_pr_diff_fails(self):
        for head_files in ([pfile("a.txt", "+hello", "+conflict fix")], [pfile("a.txt", "+hello"), pfile("b.txt", "+new")], [pfile("a.txt", "+bye")]):
            errs = self.check(self.api(files_head=head_files))
            self.assertEqual(len(errs), 1)
            self.assertIn("re-run QA", errs[0])
            self.assertIn("changed the PR's own diff", errs[0])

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
        a.first("GET", f"/repos/o/r/compare/main...{self.REV}", ApiError(500, "boom"))
        self.assertTrue(self.check(a))
        self.assertTrue(self.check(self.api(total=300)))
        self.assertTrue(self.check(self.api(after=[fcommit(i + 1000, 1) for i in range(250)])))
        big = [pfile(f"f{i}.txt", "+x") for i in range(300)]
        self.assertTrue(self.check(self.api(files_rev=big, files_head=big)))
        nopatch = [{"filename": "img.png", "status": "modified", "changes": 0}]
        self.assertEqual(self.check(self.api(files_rev=nopatch, files_head=nopatch)), [])
        nopatch[0]["changes"] = 4
        self.assertTrue(self.check(self.api(files_rev=nopatch, files_head=nopatch)))

    def test_not_ahead_fails(self):
        self.assertTrue(self.check(self.api(status="diverged")))

    def test_run_uses_it(self):
        a = self.api()
        a.on("GET", "repos/{repo}/pulls/5", {"head": {"ref": "claude/feat-1-x", "sha": sha(self.M)}, "base": {"ref": "main"}, "body": BUILT})
        a.on("GET", "repos/{repo}/issues/5/comments", [comment(report(extra=f"Reviewed head: {self.REV}\n"))])
        self.assertEqual(mg.run(a, 5, lambda _: None, qa_bases=("main",)), 0)
