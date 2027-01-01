"""The low risk tier (#512): low_risk_paths, the merge gate, the QA checks, the QA queue and drafts. No network."""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.validate_bugs_linked import BugsLinked
from botvaerk_checks.checks.validate_qa_report import ValidateQaReport
from botvaerk_checks.checks.validate_qa_tier import ValidateQaTier
from botvaerk_checks.config import Config, ConfigError
from botvaerk_checks.context.fixture import FixtureContext
from botvaerk_checks.context.github import GitHubContext
from botvaerk_checks.lib import low_risk, qa_tier, rules
from botvaerk_gate import merge_gate as mg

from . import test_merge_bot as tmb
from .fake_gh import ApiError, FakeApi

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
HEAD, BASE, MERGE_BASE = "a" * 40, "b" * 40, "c" * 40
LOW = ["docs/**/*.md", "README.md"]
BUILT = "Built by: build | Sonnet 5.5\n"


def read(path):
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        return f.read()


def api(old, new, comments=(), head=HEAD, truncated=False, branch="claude/x"):
    """A PR whose merge base has the tree `old` and whose head has `new`: {path: blob} or {path: (blob, mode, type)}."""
    def tree(files):
        entries = [{"path": p, **dict(zip(("sha", "mode", "type"), v if isinstance(v, tuple) else (v, "100644", "blob")))}
                   for p, v in files.items()]
        return {"tree": entries + [{"path": "docs", "sha": str(files), "mode": "040000", "type": "tree"}], "truncated": truncated}
    a = FakeApi()
    for prefix in ("repos/{repo}", "/repos/{repo}", "repos/o/r"):
        a.on("GET", f"{prefix}/pulls/5", {"head": {"ref": branch, "sha": head}, "base": {"ref": "main", "sha": BASE}, "body": BUILT})
    a.on("GET", "repos/{repo}/issues/5/comments", list(comments))
    a.on("GET", f"/repos/{{repo}}/compare/{BASE}...{HEAD}", {"merge_base_commit": {"sha": MERGE_BASE}})
    a.on("GET", f"/repos/{{repo}}/git/trees/{MERGE_BASE}", tree(old))
    a.on("GET", f"/repos/{{repo}}/git/trees/{HEAD}", tree(new))
    return a


def problem(old, new, low=LOW, entries=(), **kw):
    return mg.low_risk_problem(api(old, new, **kw), 5, low, {}, entries, HEAD)


def gate(a, config=None, path=None):
    out = []
    with tempfile.TemporaryDirectory() as d:
        if path is None:
            path = os.path.join(d, "config.json")
            with open(path, "w") as f:
                f.write(config if isinstance(config, str) else json.dumps({"low_risk_paths": LOW} if config is None else config))
        code = mg.run(a, 5, out.append, config_path=path)
    return code, "\n".join(out)


def report(verdict, assoc="OWNER"):
    return {"id": 1, "created_at": "2027-01-01T00:00:00Z", "author_association": assoc,
            "body": f"### QA report\nQA by: qa | Opus 5\nOverall: {verdict}\n"}


DOC = ({"docs/a.md": "1"}, {"docs/a.md": "2"})


class ListTest(unittest.TestCase):
    def test_star_stays_in_its_folder_and_double_star_does_not(self):
        self.assertTrue(low_risk.matches("docs/a.md", "docs/*.md"))
        self.assertFalse(low_risk.matches("docs/x/a.md", "docs/*.md"))
        for path in ("docs/a.md", "docs/x/y/a.md"):
            self.assertTrue(low_risk.matches(path, "docs/**/*.md"), path)
        for path, glob in (("a/README.md", "README.md"), ("README.md.bak", "README.md"), ("docs", "docs/**"),
                           ("docsx/a.md", "docs/**")):
            self.assertFalse(low_risk.matches(path, glob), (path, glob))

    def test_an_invalid_list_is_a_config_error(self):
        for bad in (None, "docs/*", [1], [""], ["/docs/*"], ["docs/"], ["./a"], ["../a"], ["a//b"], ["docs/**.md"], [" a"]):
            with self.subTest(bad=bad), self.assertRaises(ConfigError):
                Config({"low_risk_paths": bad})
        self.assertEqual(Config({}).low_risk_paths, ())


class ChangeTest(unittest.TestCase):
    def test_every_file_must_be_on_the_list(self):
        self.assertIsNone(problem(*DOC))
        self.assertIn("src/a.py", problem({}, {"docs/a.md": "1", "src/a.py": "2"}))

    def test_the_old_name_of_a_rename_counts(self):
        self.assertIn("src/a.md", problem({"src/a.md": "1"}, {"docs/a.md": "1"}))

    def test_protected_and_risky_are_never_low(self):
        for path, entries in (("docs/adr/0001-x.md", ()), ("docs/tokens.md", ()), ("docs/CODEOWNERS", ()),
                              (".github/workflows/a.yml", ()), ("docs/ops/a.md", ("docs/ops/",))):
            self.assertIsNotNone(problem({}, {path: "1"}, ["**"], entries), path)
        self.assertIsNotNone(qa_tier.path_problem(["toolkit/x.py"], ["**"], {"risky_globs": ["x/*"]}))

    def test_only_plain_files(self):
        for entry in (("2", "120000", "blob"), ("2", "160000", "commit"), ("2", "100755", "blob")):
            self.assertIn("not a plain file", problem({"docs/a.md": "1"}, {"docs/a.md": entry}), entry)
        self.assertIn("not a plain file", problem({"docs/a.md": ("1", "100755", "blob")}, {"docs/a.md": "1"}))
        self.assertIn("not a plain file", problem({"docs/a.md": ("1", "120000", "blob")}, {}))

    def test_anything_unreadable_is_not_low(self):
        self.assertIn("truncated", problem(*DOC, truncated=True))
        self.assertIn("head", problem(*DOC, head="d" * 40))
        self.assertIn("cannot be read", mg.low_risk_problem(FakeApi(), 5, LOW, {}, (), HEAD))
        self.assertEqual(problem(DOC[0], DOC[0]), "no changed file")
        self.assertIsNotNone(problem(*DOC, low=()))


class GateTest(unittest.TestCase):
    def test_low_needs_no_report(self):
        code, out = gate(api(*DOC))
        self.assertEqual(code, 0, out)
        self.assertIn("QA level: low", out)

    def test_other_changes_still_need_one_and_say_why(self):
        code, out = gate(api({}, {"src/a.py": "1"}))
        self.assertEqual(code, 1, out)
        self.assertIn("'src/a.py' is not on low_risk_paths", out)

    def test_a_trusted_report_that_does_not_pass_still_blocks(self):
        for verdict in ("FAIL", "PASS | FAIL", "CONCERNS"):
            code, out = gate(api(*DOC, comments=[report(verdict)]))
            self.assertEqual(code, 1, (verdict, out))
        self.assertEqual(gate(api(*DOC, comments=[report("PASS")]))[0], 0)
        self.assertEqual(gate(api(*DOC, comments=[report("FAIL", "NONE")]))[0], 0)

    def test_a_bad_or_unreadable_config_needs_qa(self):
        for config in ("{", '{"low_risk_paths": "docs/*"}', '{"low_risk_paths": ["**"], "protected_paths": null}'):
            code, out = gate(api(*DOC), config)
            self.assertEqual(code, 1, out)
            self.assertIn("cannot read", out)

    def test_without_the_list_the_output_is_as_before(self):
        for kw in ({"config": {}}, {"path": "/nonexistent"}):
            a, before = api(*DOC), []
            self.assertEqual(mg.run(api(*DOC), 5, before.append), 1)
            self.assertEqual(gate(a, **kw), (1, "\n".join(before)))
            self.assertFalse(any("trees" in c[1] for c in a.calls))

    def test_the_workflow_passes_the_base_config(self):
        step = read(".github/workflows/reusable-merge-gate.yml").split("- name: Independent QA")[1]
        self.assertIn("args=(--config base/.botvaerk/config.json)", step)


def check(cls, files, lines=5, comments=(), config=None, **data):
    return cls().run(FixtureContext({"pr": {"additions": lines, "deletions": 0}, "changed_files": files, "comments": list(comments),
                                     "config": {"low_risk_paths": LOW} if config is None else config, **data}))


class CheckTest(unittest.TestCase):
    def test_low_whatever_the_size_and_no_report_skips_with_the_reason(self):
        r = check(ValidateQaTier, ["docs/a.md"], 5000)
        self.assertIn("tier=low", r.evidence)
        r = check(ValidateQaReport, ["docs/a.md"])
        self.assertEqual(r.status, Status.SKIP)
        self.assertIn("no QA report required", r.findings[0])
        r = check(BugsLinked, ["docs/a.md"])
        self.assertEqual((r.status, r.findings), (Status.SKIP, ("no QA report comment yet",)))

    def test_a_report_that_says_fail_still_fails(self):
        r = check(ValidateQaReport, ["docs/a.md"], comments=[report("FAIL")], issue={"number": 1, "body": ""})
        self.assertEqual(r.status, Status.FAIL)

    def test_not_low_when_the_change_itself_is_not_plain(self):
        for cls in (ValidateQaTier, ValidateQaReport):
            r = check(cls, ["docs/a.md"], low_risk_problem="a symlink", issue={"number": 1, "body": ""})
            self.assertNotIn("tier=low", r.evidence)

    def test_no_confirmation_is_not_low(self):
        self.assertEqual(qa_tier.tier(["docs/a.md"], 50, low=LOW), "light")

    def test_without_the_list_nothing_changes(self):
        self.assertEqual(check(ValidateQaTier, ["docs/a.md"], 50, config={}).evidence, qa_tier.EVIDENCE.format("light"))
        self.assertEqual(check(ValidateQaReport, ["docs/a.md"], config={}).status, Status.FAIL)
        self.assertEqual(qa_tier.tier(["a.py"], 0, {"deep_lines": 0}), "light")

    def test_deep_lines_zero_is_honoured(self):
        for lines in (0, 1, None):
            self.assertEqual(qa_tier.tier(["a.py"], lines, {"deep_lines": 0}, low=LOW), "deep", lines)

    def test_github_context_reads_the_trees(self):
        for new, want in (("2", None), (("2", "120000", "blob"), "not a plain file")):
            a = api(DOC[0], {"docs/a.md": new})
            gh = lambda p, a=a: a.get(p if p.endswith("/pulls/5") else "/" + p)
            got = GitHubContext("o/r", 5, gh=gh).low_risk_problem(LOW, {}, ())
            self.assertTrue(got is None if want is None else want in got, got)


class RepoTest(unittest.TestCase):
    def test_botvaerks_own_config(self):
        config = Config.load(os.path.join(ROOT, ".botvaerk", "config.json"))

        def level(path):
            return qa_tier.tier([path], 1, config.params("validate.qa-tier"), config.protected_paths,
                                config.low_risk_paths, lambda: None)
        for path in ("docs/why.md", "docs/a11y/manual-checklist.md", "README.md", "changelog.d/512-risk-level.md"):
            self.assertEqual(level(path), "low", path)
        for path in ("docs/adr/0165-learning-loop.md", "docs/CODEOWNERS", "docs/demo/sloppy-pr.json", "toolkit/README.md",
                     "toolkit/docs/trunk-flow.md", "plugins/botvaerk/skills/qa/SKILL.md", "plugins/botvaerk/README.md",
                     ".github/workflows/merge-gate.yml", ".botvaerk/config.json", "CHANGELOG.md", "NOTICE", "LICENSE",
                     "scripts/flow_report.py"):
            self.assertEqual(level(path), "deep", path)
        for path in ("docs/CLAUDE.md", "docs/claude.local.md", "docs/x/Agents.md", "docs/x/AGENTS.Override.md", "docs/GEMINI.md", "docs/Skill.md",
                     "changelog.d/CLAUDE.md", "docs/.claude/agents/x.md", "docs/.cursor/rules.md", ".github/x.md"):
            self.assertEqual(level(path), "deep", path)
            self.assertIn("instructs agents", qa_tier.path_problem([path], ["**"]), path)


class QueueTest(unittest.TestCase):
    """Runs the script of merge-qa-queue.yml with a fake `gh` and engine."""
    def run_queue(self, tier):
        script = textwrap.dedent(read(".github/workflows/merge-qa-queue.yml").split("        run: |\n")[-1])
        pr = {"state": "open", "draft": False, "head": {"repo": {"full_name": "o/r"}},
              "labels": [{"name": "qa:needed"}, {"name": "qa:tier-deep"}]}
        results = [{"check_id": "validate.qa-tier", "status": "PASS", "evidence": f"tier={tier}; x"},
                   {"check_id": "validate.qa-report", "status": "FAIL", "evidence": ""}]
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "log")
            for name, body in (("gh", f'echo "$*" >> "{log}"\ncase "$*" in "api repos/o/r/pulls/5") echo \'{json.dumps(pr)}\';; esac\n'),
                               ("python3", f"echo '{json.dumps(results)}'\n")):
                with open(os.path.join(d, name), "w") as f:
                    f.write("#!/bin/sh\n" + body)
                os.chmod(os.path.join(d, name), 0o755)
            env = {**os.environ, "PATH": d + os.pathsep + os.environ["PATH"], "REPO": "o/r", "PR_NUMBER": "5",
                   "RUNNER_TEMP": d, "GITHUB_WORKSPACE": d}
            subprocess.run(["bash", "-c", script], env=env, check=True, capture_output=True)
            with open(log) as f:
                calls = f.read()
        return calls.count("-X DELETE"), calls.count("-X POST")

    def test_low_gets_no_qa_label_and_loses_old_ones(self):
        self.assertEqual(self.run_queue("low"), (2, 0))
        self.assertEqual(self.run_queue("deep"), (0, 0))   # control: both labels already there
        self.assertEqual(self.run_queue("light")[1], 1)


class DraftAndBotTest(unittest.TestCase):
    def test_only_the_caller_job_is_skipped_and_only_on_a_draft_pull_request(self):
        caller = rules.load_workflow(read(".github/workflows/merge-gate.yml"))
        self.assertEqual(caller["jobs"]["gate"]["if"], "github.event_name != 'pull_request' || !github.event.pull_request.draft")
        self.assertNotIn("if", rules.load_workflow(read(".github/workflows/reusable-merge-gate.yml"))["jobs"]["merge-gate"])
        for event in ("ready_for_review", "labeled"):
            self.assertIn(event, read(".github/workflows/merge-gate.yml").split("jobs:")[0].split("types:")[1].split("\n")[0])

    def test_the_bot_never_reads_a_skipped_or_red_check_as_green(self):
        cfg = dict(tmb.CFG, required_checks=["build", "gate / merge-gate"])
        for runs in ([tmb.run_(1), tmb.run_(2, "gate", "skipped", wf=2)],
                     [tmb.run_(1, conclusion="failure"), tmb.run_(2, "gate / merge-gate", wf=2)]):
            self.assertEqual(tmb.decide(tmb.Fake(runs), cfg)[0], "refuse")
        self.assertEqual(tmb.decide(tmb.Fake([tmb.run_(1, status="queued"), tmb.run_(2, "gate", "skipped", wf=2)]), cfg)[0], "wait")


if __name__ == "__main__":
    unittest.main()
