# Unit tests of botvaerk_rc.merge_gate (sub-issue gate for batch -> rc, independent QA for claude -> batch).
# No network: the GitHub API is faked.
import contextlib
import io
import json
import os
import tempfile
import unittest

from botvaerk_rc import merge_gate as mg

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


def subs(*states):
    return [{"number": 100 + i, "state": s} for i, s in enumerate(states)]


class GatesTest(unittest.TestCase):
    def api(self, sub=None):
        a = FakeApi()
        if sub is not None:
            a.on("GET", "repos/{repo}/issues/7/sub_issues", sub)
        return a

    def test_batch_to_rc_needs_all_sub_issues_closed(self):
        g = mg.evaluate("batch/7-x", "rc/2026-12-10", self.api(subs("closed", "closed")), "", [])
        self.assertEqual(g, [("sub-issues", [])])
        g = mg.evaluate("batch/7-x", "rc/2026-12-10", self.api(subs("closed", "open")), "", [])
        self.assertTrue(g[0][1])

    def test_zero_sub_issues_and_api_error_fail_closed(self):
        self.assertTrue(mg.evaluate("batch/7-x", "rc/2026-12-10", self.api([]), "", [])[0][1])
        self.assertTrue(mg.evaluate("batch/7-x", "rc/2026-12-10", self.api(ApiError(502, "x")), "", [])[0][1])
        self.assertTrue(mg.evaluate("batch/7-x", "rc/2026-12-10", self.api(), "", [])[0][1])   # no route = 404

    def test_unparsable_batch_name_fails(self):
        self.assertTrue(mg.evaluate("batch/notanissue", "rc/2026-12-10", self.api(), "", [])[0][1])

    def test_claude_to_batch_needs_qa(self):
        g = mg.evaluate("claude/feat-1-x", "batch/7-x", self.api(), BUILT, [])
        self.assertEqual(g[0][0], "independent-qa")
        self.assertTrue(g[0][1])
        g = mg.evaluate("claude/feat-1-x", "batch/7-x", self.api(), BUILT, [comment(report())])
        self.assertEqual(g, [("independent-qa", [])])

    def test_claude_to_next_needs_qa(self):
        g = mg.evaluate("claude/feat-1-x", "next", self.api(), BUILT, [])
        self.assertEqual(g[0][0], "independent-qa")
        self.assertTrue(g[0][1])
        g = mg.evaluate("claude/feat-1-x", "next", self.api(), BUILT, [comment(report())])
        self.assertEqual(g, [("independent-qa", [])])
        self.assertEqual(mg.evaluate("claude/feat-1-x", "next-test/1", self.api(), BUILT, []), [])

    def test_other_pairs_have_no_extra_gate(self):
        for h, b in (("rc/2026-12-10", "main"), ("dependabot/pip/x", "main"), ("main", "batch/7-x"),
                     ("batch/7-x", "main"), ("claude/x", "main")):
            with self.subTest(h=h, b=b):
                self.assertEqual(mg.evaluate(h, b, self.api(), "", []), [])


class RunTest(unittest.TestCase):
    def pr_api(self, head, base, comments=(), body=BUILT):
        a = FakeApi()
        a.on("GET", "repos/{repo}/pulls/5", {"head": {"ref": head}, "base": {"ref": base}, "body": body})
        a.on("GET", "repos/{repo}/issues/5/comments", list(comments))
        return a

    def test_exit_codes(self):
        out = []
        self.assertEqual(mg.run(self.pr_api("claude/feat-1-x", "batch/7-x", [comment(report())]), 5, out.append), 0)
        self.assertEqual(mg.run(self.pr_api("claude/feat-1-x", "batch/7-x", []), 5, out.append), 1)
        self.assertEqual(mg.run(self.pr_api("rc/2026-12-10", "main"), 5, out.append), 0)
        self.assertIn("[FAIL] independent-qa", out[1])

    def test_unreadable_pr_fails_closed(self):
        out = []
        self.assertEqual(mg.run(FakeApi(), 5, out.append), 1)
        self.assertIn("failing closed", out[0])


class SwitchesTest(unittest.TestCase):
    api = GatesTest.api

    def test_qa_gate_can_be_switched_off_but_sub_issues_stay(self):
        g = mg.evaluate("claude/feat-1-x", "batch/7-x", self.api(), BUILT, [], require_qa=False)
        self.assertEqual(g, [])
        g = mg.evaluate("batch/7-x", "rc/2026-12-10", self.api(subs("open")), "", [], require_qa=False)
        self.assertTrue(g[0][1])

    def test_unsafe_head_does_not_match_globs(self):
        for h, b in (("xclaude/a", "batch/7-x"), ("claude/a", "xbatch/7-x"), ("xbatch/7-x", "rc/2026-12-10")):
            self.assertEqual(mg.evaluate(h, b, self.api(), BUILT, []), [], (h, b))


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
        rules = [{"head": "claude/*", "bases": ["batch/*"]}, {"head": "batch/*", "bases": ["rc/*"]},
                 {"head": "rc/*", "bases": ["main"]}]
        cfg = dict(self.CFG, params={"build.base-allowed": {"allowed_bases": rules}})
        with tempfile.TemporaryDirectory() as d:
            mg.export_trusted_root(self.write(d, cfg), d, ["release_sources"])
            with open(os.path.join(d, ".botvaerk", "config.json")) as f:
                conf = json.load(f)
            for head, base, want in (("claude/feat-1-x", "batch/1-x", Status.PASS), ("claude/feat-1-x", "main", Status.FAIL),
                                     ("batch/1-x", "main", Status.FAIL), ("rc/2026-12-10", "main", Status.PASS)):
                ctx = FixtureContext({"pr": {"head_ref": head, "base_ref": base, "user": "u", "body": ""}, "config": conf})
                self.assertEqual(BaseAllowed().run(ctx).status, want, (head, base))


class MainTest(unittest.TestCase):
    def test_main_runs_the_gate_and_honours_no_require_qa(self):
        a = FakeApi()
        a.on("GET", "repos/{repo}/pulls/5", {"head": {"ref": "claude/feat-1-x"}, "base": {"ref": "batch/7-x"}, "body": ""})
        a.on("GET", "repos/{repo}/issues/5/comments", [])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(mg.main(["--pr", "5"], api=a), 1)
            self.assertEqual(mg.main(["--pr", "5", "--no-require-qa"], api=a), 0)


if __name__ == "__main__":
    unittest.main()
