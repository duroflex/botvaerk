"""Parity: the engine checks agree with the old PR scripts on pass/fail over a table of cases.

build.branch-name    vs .github/scripts/branch_policy.sh (branch-name rules only; the body always satisfies Closes)
build.changelog-fragment vs scripts/check_fragments.py
build.versions       vs scripts/check_versions.py
build.pr-evidence    vs scripts/check_pr_body.py (evidence half; the body always satisfies Closes)
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_branch_name import BranchName
from botvaerk_checks.checks.build_changelog_fragment import ChangelogFragment
from botvaerk_checks.checks.build_pr_evidence import PrEvidence
from botvaerk_checks.checks.build_versions import Versions
from botvaerk_checks.context.fixture import FixtureContext

from .helpers import pr

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
BRANCH_SH = os.path.join(ROOT, ".github", "scripts", "branch_policy.sh")
FRAGMENTS_PY = os.path.join(ROOT, "scripts", "check_fragments.py")
VERSIONS_PY = os.path.join(ROOT, "scripts", "check_versions.py")
PR_BODY_PY = os.path.join(ROOT, "scripts", "check_pr_body.py")


def run_old(argv, env=None, cwd=None):
    e = {k: v for k, v in os.environ.items() if k not in ("HEAD_REF", "PR_BODY", "PR_LABELS", "CHANGED_FILES", "FRAGMENTS_DIR", "BASE_REF")}
    e.update(env or {})
    p = subprocess.run(argv, env=e, cwd=cwd, capture_output=True, text=True)
    return p.returncode == 0


def closes_for(ref):
    m = re.match(r"^claude/[a-z]+-(\d+)-", ref)
    return f"Closes #{m.group(1)}" if m else ""


BRANCHES = [
    "claude/feat-5-thing", "claude/feat-thing", "claude/fix-9-a-b", "claude/fix-bug", "claude/docs-tidy",
    "claude/chore-x", "claude/chore-3-x", "claude/sec-x", "claude/eval-4-y", "claude/wat-1-x", "claude/feat-5-Bad",
    "claude/feat-5-a--b", "claude/feat-5-", "claude/feat", "claude/feat-", "claude/docs-12", "claude/docs-x_y",
    "main", "feature/x", "dependabot/pip/x", "claude/Feat-5-x",
]


class BranchNameParity(unittest.TestCase):
    def test_cases(self):
        self.assertGreaterEqual(len(BRANCHES), 8)
        for ref in BRANCHES:
            with self.subTest(ref):
                body = closes_for(ref)
                old = run_old(["bash", BRANCH_SH], {"HEAD_REF": ref, "PR_BODY": body})
                new = BranchName().run(FixtureContext(pr(ref, body))).status
                self.assertEqual(new != Status.FAIL, old, f"old pass={old}, new {new.value}")


def frag_case(name, ref, labels=(), files=None):
    """files: path (relative to repo) -> content; every key is a changed file."""
    return {"name": name, "ref": ref, "labels": list(labels), "files": files or {}}


FRAG_CASES = [
    frag_case("good fragment", "claude/feat-5-x", files={"changelog.d/5-x.md": "- added x\n"}),
    frag_case("no fragment", "claude/feat-5-x"),
    frag_case("fragment for other issue", "claude/feat-5-x", files={"changelog.d/6-x.md": "- y\n"}),
    frag_case("docs needs none", "claude/docs-tidy"),
    frag_case("docs with issue needs none", "claude/docs-5-x"),
    frag_case("no-changelog label", "claude/feat-5-x", ["no-changelog"]),
    frag_case("no issue in branch", "claude/chore-x"),
    frag_case("dependabot", "dependabot/pip/x", files={"CHANGELOG.md": "x"}),
    frag_case("release branch edits changelog", "claude/chore-release-1-2", files={"CHANGELOG.md": "x"}),
    frag_case("release branch with issue edits changelog", "claude/chore-9-release-1-2", files={"CHANGELOG.md": "x"}),
    frag_case("changelog edit without label", "claude/feat-5-x", files={"CHANGELOG.md": "x", "changelog.d/5-x.md": "- a\n"}),
    frag_case("changelog edit with label", "claude/feat-5-x", ["changelog-edit"], {"CHANGELOG.md": "x", "changelog.d/5-x.md": "- a\n"}),
    frag_case("empty fragment", "claude/feat-5-x", files={"changelog.d/5-x.md": "  \n"}),
    frag_case("bad fragment name", "claude/feat-5-x", files={"changelog.d/5-x.md": "- a\n", "changelog.d/Bad_Name.md": "- b\n"}),
    frag_case("name without issue", "claude/feat-5-x", files={"changelog.d/5-x.md": "- a\n", "changelog.d/topic.md": "- b\n"}),
    frag_case("legacy name", "claude/feat-5-x", files={"changelog.d/5-x.md": "- a\n", "changelog.d/legacy-3-old.md": "- b\n"}),
    frag_case("non-md file", "claude/feat-5-x", files={"changelog.d/5-x.md": "- a\n", "changelog.d/notes.txt": "n"}),
    frag_case("readme ignored", "claude/feat-5-x", files={"changelog.d/5-x.md": "- a\n", "changelog.d/README.md": ""}),
    frag_case("fragment outside dir", "claude/feat-5-x", files={"changelog.d/5-x.md": "- a\n", "docs/Bad_Name.md": ""}),
    frag_case("non-claude branch", "feature/x", files={"changelog.d/Bad.md": "- a\n"}),
    frag_case("weird branch no issue, edits changelog", "claude/fix-bug", files={"CHANGELOG.md": "x"}),
]


class FragmentParity(unittest.TestCase):
    def test_cases(self):
        self.assertGreaterEqual(len(FRAG_CASES), 8)
        for c in FRAG_CASES:
            with self.subTest(c["name"]):
                with tempfile.TemporaryDirectory() as tmp:
                    frag_dir = os.path.join(tmp, "changelog.d")
                    os.makedirs(frag_dir)
                    for path, text in c["files"].items():
                        if path.startswith("changelog.d/"):
                            with open(os.path.join(tmp, path), "w", encoding="utf-8") as f:
                                f.write(text)
                    old = run_old([sys.executable, FRAGMENTS_PY], {
                        "HEAD_REF": c["ref"], "PR_LABELS": ",".join(c["labels"]),
                        "CHANGED_FILES": "\n".join(c["files"]), "FRAGMENTS_DIR": frag_dir})
                ctx = FixtureContext({"pr": {"head_ref": c["ref"], "body": ""}, "labels": c["labels"],
                                      "changed_files": list(c["files"]), "files": c["files"]})
                new = ChangelogFragment().run(ctx).status
                self.assertEqual(new != Status.FAIL, old, f"old pass={old}, new {new.value}")


PLUGIN = "plugins/botvaerk/.claude-plugin/plugin.json"
VERSION_CASES = [
    ("match", {"version": "0.2.0"}, "# Changelog\n\n## Unreleased\n- x\n\n## 0.2.0\n- y\n"),
    ("match v prefix", {"version": "1.0.0"}, "## v1.0.0\n"),
    ("mismatch", {"version": "0.1.0"}, "## 0.2.0\n"),
    ("older heading only matches", {"version": "0.1.0"}, "## 0.2.0\n\n## 0.1.0\n"),
    ("unreleased only", {"version": "0.1.0"}, "## Unreleased\n- x\n"),
    ("no headings, no version", {}, "# Changelog\n"),
    ("no version field", {}, "## 0.1.0\n"),
    ("two-part heading ignored", {"version": "0.2.0"}, "## 0.2\n\n## 0.2.0\n"),
    ("pre-release heading ignored", {"version": "0.2.0"}, "## 0.3.0-rc1\n\n## 0.2.0\n"),
    ("trailing text ignored", {"version": "0.2.0"}, "## 0.3.0 (2026-01-01)\n\n## 0.2.0\n"),
    ("empty changelog", {"version": "0.1.0"}, ""),
]


class VersionsParity(unittest.TestCase):
    def test_cases(self):
        self.assertGreaterEqual(len(VERSION_CASES), 8)
        for name, plugin, log in VERSION_CASES:
            with self.subTest(name):
                with tempfile.TemporaryDirectory() as tmp:
                    pj, cl = os.path.join(tmp, "plugin.json"), os.path.join(tmp, "CHANGELOG.md")
                    with open(pj, "w", encoding="utf-8") as f:
                        json.dump(plugin, f)
                    with open(cl, "w", encoding="utf-8") as f:
                        f.write(log)
                    old = run_old([sys.executable, VERSIONS_PY, pj, cl])
                ctx = FixtureContext({"files": {PLUGIN: json.dumps(plugin), "CHANGELOG.md": log}})
                new = Versions().run(ctx).status
                self.assertEqual(new != Status.FAIL, old, f"old pass={old}, new {new.value}")


EVIDENCE_CASES = [
    ("fenced output", "claude/docs-x", "## How it was verified\n```\nRan 3 tests\nOK\n```\n"),
    ("weak: No evidence yet + any line", "claude/docs-x", "## Evidence\nNo evidence yet\n\nsome other line\n"),
    ("weak: heading only", "claude/docs-x", "## How it was verified\n"),
    ("empty fence only", "claude/docs-x", "## How it was verified\n```\n```\n"),
    ("empty body", "claude/docs-x", ""),
    ("no heading", "claude/docs-x", "Just did stuff\nand more\n"),
    ("heading then next heading", "claude/docs-x", "## Verified\n## Summary\nlots of text\n"),
    ("bold line", "claude/docs-x", "**Verification:** ran the suite, 12 passed\n"),
    ("plain evidence line then text", "claude/docs-x", "Evidence:\nran it\n"),
    ("line with word inside", "claude/docs-x", "This was verified manually\n"),
    ("tilde fence only", "claude/docs-x", "### Verification\n~~~\n~~~\n"),
    ("dependabot, no evidence", "dependabot/pip/x", ""),
    ("release branch", "claude/chore-release-1-2", "## How it was verified\n```\nok\n```\n"),
    ("release branch, no evidence", "claude/chore-release-1-2", "notes\n"),
    ("issue branch with Closes, evidence", "claude/feat-5-x", "Closes #5\n\n## Verified\nran tests\n"),
    ("issue branch with Closes, none", "claude/feat-5-x", "Closes #5\n"),
]


class EvidenceParity(unittest.TestCase):
    def test_cases(self):
        self.assertGreaterEqual(len(EVIDENCE_CASES), 8)
        for name, ref, body in EVIDENCE_CASES:
            with self.subTest(name):
                full = body if not re.match(r"^claude/[a-z]+-\d+-", ref) or "Closes" in body else body + "\n" + closes_for(ref)
                old = run_old([sys.executable, PR_BODY_PY], {"HEAD_REF": ref, "PR_BODY": full})
                new = PrEvidence().run(FixtureContext(pr(ref, full))).status
                self.assertEqual(new != Status.FAIL, old, f"old pass={old}, new {new.value}")


if __name__ == "__main__":
    unittest.main()
