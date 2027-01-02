"""The commands that hold what workflows did in shell (#532): pr-info, the QA queue and the QA bases of the merge gate."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from botvaerk_checks import pr_info
from botvaerk_forge.fake import FakeForge
from botvaerk_gate import merge_gate, qa_queue

ENV = "botvaerk_forge.ci.os.environ"


def pr(state="open", head="claude/feat-1-x", repo="o/r", draft=False, labels=()):
    return {"number": 5, "state": state, "draft": draft, "base": {"sha": "b" * 40, "ref": "main"},
            "head": {"sha": "h" * 40, "ref": head, "repo": {"full_name": repo}}, "labels": [{"name": n} for n in labels]}


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.out = os.path.join(tmp.name, "output")
        patch = mock.patch.dict(os.environ, {"GITHUB_OUTPUT": self.out, "GITHUB_REPOSITORY": "o/r"})
        patch.start()
        self.addCleanup(patch.stop)

    def call(self, fn, *args, **kw):
        text = io.StringIO()
        with contextlib.redirect_stdout(text), contextlib.redirect_stderr(text):
            rc = fn(*args, **kw)
        return rc, text.getvalue()

    def outputs(self):
        if not os.path.exists(self.out):
            return {}
        with open(self.out, encoding="utf-8") as f:
            return dict(line.split("=", 1) for line in f.read().splitlines())


class PrInfo(Case):
    def info(self, pull, *args):
        return self.call(pr_info.main, ["--pr", "5", "--run-sha", "h" * 40, *args], forge=FakeForge(prs={5: pull}))

    def test_an_open_pr_at_the_runs_commit_gives_its_values(self):
        self.assertEqual(self.info(pr(labels=("a", "b")))[0], 0)
        self.assertEqual(self.outputs(), {"base": "b" * 40, "head": "h" * 40, "head_ref": "claude/feat-1-x",
                                          "base_ref": "main", "labels": "a,b"})

    def test_closed_stale_missing_or_odd_fails_and_writes_nothing(self):
        stale = pr()
        stale["head"]["sha"] = "0" * 40
        for pull, word in ((pr(state="closed"), "not open"), (stale, "stale run"), ({"state": "open"}, "cannot read")):
            rc, out = self.info(pull)
            self.assertEqual((rc, self.outputs()), (1, {}))
            self.assertIn(word, out)
        for number in ("", "5a", "-1", "5 6"):
            self.assertEqual(self.call(pr_info.main, ["--pr", number], forge=FakeForge())[0], 1, number)
        self.assertEqual(self.call(pr_info.main, ["--pr", "9"], forge=FakeForge())[0], 1)

    def test_skip_main_only_for_the_own_main(self):
        for pull, want in ((pr(head="main"), {"skip": "true"}), (pr(head="main", repo="x/r"), {}), (pr(), {})):
            if os.path.exists(self.out):
                os.unlink(self.out)
            self.assertEqual(self.info(pull, "--skip-main")[0], 0)
            self.assertEqual(self.outputs(), want)


class QaQueue(Case):
    def queue(self, pull, tier="deep", report="FAIL", rc=1, out=None):
        forge = FakeForge(prs={5: pull})
        results = [{"check_id": "validate.qa-tier", "status": "PASS", "evidence": f"tier={tier}; x"},
                   {"check_id": "validate.qa-report", "status": report, "evidence": ""}]
        self.argv = None

        def runner(argv):
            self.argv = argv
            return rc, json.dumps(results) if out is None else out
        code, _ = self.call(qa_queue.main, ["--pr", "5", "--trusted-root", "t"], forge=forge, runner=runner)
        return code, [w for w in forge.writes if w[0] != "create_label"]

    def test_labels_follow_the_tier_and_the_report(self):
        self.assertEqual(self.queue(pr()), (0, [("add_labels", 5, ["qa:needed"]), ("add_labels", 5, ["qa:tier-deep"])]))
        self.assertIn("validate.qa-tier,validate.qa-report", self.argv)
        self.assertEqual(self.argv[self.argv.index("--trusted-root") + 1], "t")
        old = ("qa:needed", "qa:tier-deep", "bug")
        self.assertEqual(self.queue(pr(labels=old), report="PASS", rc=0),
                         (0, [("remove_label", 5, "qa:needed"), ("remove_label", 5, "qa:tier-deep"), ("add_labels", 5, ["qa:done"])]))
        for kw in ({"tier": "low"}, {"tier": "trivial"}):
            self.assertEqual(len(self.queue(pr(labels=old), **kw)[1]), 2, kw)
        self.assertEqual(len(self.queue(pr(labels=old, draft=True))[1]), 2)

    def test_closed_fork_or_no_tier_changes_nothing(self):
        self.assertEqual(self.queue(pr(state="closed", labels=("qa:done",))), (0, []))
        self.assertEqual(self.queue(pr(repo="x/r")), (0, []))
        self.assertIsNone(self.argv)   # the engine never ran
        self.assertEqual(self.queue(pr(labels=("qa:done",)), tier=""), (0, []))

    def test_a_broken_engine_fails_and_changes_nothing(self):
        self.assertEqual(self.queue(pr(), rc=2), (1, []))
        self.assertEqual(self.queue(pr(), out="not json"), (1, []))
        self.assertEqual(self.call(qa_queue.main, ["--pr", "9", "--trusted-root", "t"], forge=FakeForge())[0], 1)


class Workflows(unittest.TestCase):
    """Every workflow that reads a PR on a dispatch runs `pr-info` from a ref the PR cannot choose."""

    REFS = {"pr-changelog-fragments.yml": "${{ github.event.repository.default_branch }}",
            "security-secret-scan.yml": "${{ github.event.repository.default_branch }}",
            "pr-checks.yml": "${{ github.event.pull_request.base.sha || github.event.repository.default_branch }}",
            "reusable-merge-gate.yml": "${{ inputs.toolkit_ref }}",
            "reusable-toolkit-pr.yml": "${{ inputs.toolkit_ref || github.event.repository.default_branch }}"}

    def test_the_command_comes_from_a_trusted_ref_checked_out_before_it(self):
        root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".github", "workflows")
        for name, ref in self.REFS.items():
            with self.subTest(name), open(os.path.join(root, name), encoding="utf-8") as f:
                before = f.read().split("run: python3 -m botvaerk_checks pr-info")[0]
                self.assertIn(f"ref: {ref}\n", before)
                self.assertNotIn("head.sha }}\n          path", before)


class QaBasesFromConfig(Case):
    def gate(self, text):
        path = os.path.join(self.dir, "config.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        with mock.patch.object(merge_gate, "run", return_value=0) as run:
            rc, _ = self.call(merge_gate.main, ["--pr", "5", "--config", path, "--qa-bases-from-config"], api=FakeForge())
        return rc, run.call_args.args[4] if run.called else None

    def test_the_bases_are_those_of_the_config_and_default_to_main(self):
        self.assertEqual(self.gate("{}"), (0, ("main",)))
        self.assertEqual(self.gate('{"merge_gate": {"qa_bases": ["a", "b/c"]}}'), (0, ("a", "b/c")))

    def test_a_bad_value_fails_closed(self):
        for text in ("no", "[]", '{"merge_gate": 1}', '{"merge_gate": {"qa_bases": []}}',
                     '{"merge_gate": {"qa_bases": "main"}}', '{"merge_gate": {"qa_bases": ["a b"]}}'):
            self.assertEqual(self.gate(text), (1, None), text)


if __name__ == "__main__":
    unittest.main()
