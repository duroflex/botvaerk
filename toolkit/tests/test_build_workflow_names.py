"""`build.workflow-names` and the rename to `<Group>: <What>` (#386)."""
import json
import os
import re
import subprocess
import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks import build_workflow_names as wn
from botvaerk_checks.context.trust import TrustDefaults
from botvaerk_checks.lib import rules

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
WF_DIR = ".github/workflows"
GROUPS = '{"groups": ["PR", "Merge", "Release", "Build", "Env", "Chore", "Security", "Reusable"]}'


def read(path):
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        return f.read()


class Ctx(TrustDefaults):
    def __init__(self, files, groups=GROUPS, head=None):
        self.files, self.groups, self.head, self.tree = files, groups, head, sorted(files)

    def read(self, path):
        return self.head if path == wn.PATH else self.files.get(path)

    def trusted_read(self, path):
        return self.groups if path == wn.PATH else None


def workflow(name, on="  push:"):
    head = f'name: "{name}"\n' if name is not None else ""
    return f"{head}on:\n{on}\njobs:\n  a:\n    runs-on: ubuntu-latest\n    steps:\n      - run: true\n"


def run(files, groups=GROUPS, head=None):
    return wn.WorkflowNames().run(Ctx({f"{WF_DIR}/{n}": t for n, t in files.items()}, groups, head))


def named(names):
    return json.dumps({**json.loads(GROUPS), "names": names})


def repo_workflows():
    return {f"{WF_DIR}/{n}": read(f"{WF_DIR}/{n}") for n in sorted(os.listdir(os.path.join(ROOT, WF_DIR)))}


class RepoFollowsConvention(unittest.TestCase):
    def test_every_workflow_of_this_repo_passes(self):
        result = wn.WorkflowNames().run(Ctx(repo_workflows(), read(wn.PATH), read(wn.PATH)))
        self.assertEqual((result.status, result.findings), (Status.PASS, ()))


class Check(unittest.TestCase):
    def test_good_names_pass(self):
        files = {"pr-checks.yml": workflow("PR: Checks"), "merge-qa-queue.yml": workflow("Merge: QA queue"),
                 "reusable-toolkit-pr.yml": workflow("Reusable: Toolkit PR", "  workflow_call:")}
        self.assertEqual(run(files).status, Status.PASS)

    def test_bad_names_fail(self):
        for name in ("checks", "Ops: Checks", "PR:Checks", "PR: checks", "pr: Checks", "PR: A/b", None):
            with self.subTest(name):
                self.assertEqual(run({"pr-checks.yml": workflow(name)}).status, Status.FAIL)

    def test_wrong_file_name_fails(self):
        for file_name in ("checks.yml", "pr-checks.yaml", "PR-checks.yml"):
            with self.subTest(file_name):
                result = run({file_name: workflow("PR: Checks")})
                self.assertEqual(result.status, Status.FAIL)
                self.assertIn("pr-checks.yml", result.findings[0])

    def test_reusable_means_workflow_call_only(self):
        call = "  workflow_call:"
        both = "  workflow_call:\n  push:"
        self.assertEqual(run({"reusable-x.yml": workflow("Reusable: X", both)}).status, Status.FAIL)
        self.assertEqual(run({"reusable-x.yml": workflow("Reusable: X")}).status, Status.FAIL)
        self.assertEqual(run({"pr-x.yml": workflow("PR: X", call)}).status, Status.FAIL)
        self.assertEqual(run({"pr-x.yml": workflow("PR: X", both)}).status, Status.PASS)
        for on in ("[workflow_call]", "workflow_call"):
            text = f'name: "Reusable: X"\non: {on}\njobs: {{}}\n'
            self.assertEqual(run({"reusable-x.yml": text}).status, Status.PASS, on)

    def test_unreadable_workflow_fails(self):
        self.assertEqual(run({"pr-x.yml": "name: a\nname: b\n"}).status, Status.FAIL)

    def test_without_groups_file_it_skips_and_a_bad_one_fails(self):
        files = {"checks.yml": workflow("checks")}
        self.assertEqual(run(files, None).status, Status.SKIP)
        for bad in ("{", "[]", '{"groups": []}', '{"groups": "PR"}'):
            with self.subTest(bad):
                self.assertEqual(run(files, bad).status, Status.FAIL)


class OwnNames(unittest.TestCase):
    OWN = "Create New Release"

    def test_the_own_name_and_the_conventional_one_pass(self):
        head = named({"release-cut.yml": self.OWN})
        for name in (self.OWN, "Release: Cut"):
            with self.subTest(name):
                self.assertEqual(run({"release-cut.yml": workflow(name)}, head=head).status, Status.PASS)

    def test_only_that_exact_name_for_that_file(self):
        head = named({"release-cut.yml": self.OWN})
        files = {"release-cut.yml": workflow("Create new release")}
        self.assertEqual(run(files, head=head).status, Status.FAIL)
        files = {"release-cut.yml": workflow("Release: Cut"), "release-go.yml": workflow(self.OWN)}
        self.assertEqual(run(files, head=head).status, Status.FAIL)

    def test_names_come_from_the_change_not_the_base(self):
        files = {"release-cut.yml": workflow(self.OWN)}
        self.assertEqual(run(files, named({"release-cut.yml": self.OWN})).status, Status.FAIL)
        self.assertEqual(run(files, None, named({"release-cut.yml": self.OWN})).status, Status.SKIP)

    def test_workflow_call_only_cannot_use_an_own_name(self):
        files = {"reusable-x.yml": workflow(self.OWN, "  workflow_call:")}
        self.assertEqual(run(files, head=named({"reusable-x.yml": self.OWN})).status, Status.FAIL)
        files = {"x.yml": workflow("Reusable: X")}
        self.assertEqual(run(files, head=named({"x.yml": "Reusable: X"})).status, Status.FAIL)

    def test_broken_names_fail_with_a_sentence(self):
        files = {"release-cut.yml": workflow("Release: Cut"), "pr-x.yml": workflow("PR: X")}
        cases = [(["release-cut.yml"], "must be a map"), ({"release-cut.yml": 1}, "must be a map"), (None, "must be a map"),
                 ({"release-cut": "A"}, "plain file name"), ({".github/workflows/pr-x.yml": "A"}, "plain file name"),
                 ({"release-cut.yml": " "}, "non-empty"), ({"release-cut.yml": "A\nB"}, "one-line"),
                 ({"release-cut.yml": "A", "pr-x.yml": "A"}, "twice"), ({"release-cut.yml": "PR: X"}, "already has"),
                 ({"gone.yml": "A"}, "no such workflow file")]
        for names, sentence in cases:
            with self.subTest(names=names):
                result = run(files, head=named(names))
                self.assertEqual(result.status, Status.FAIL)
                self.assertIn(sentence, " ".join(result.findings))
        self.assertEqual(run(files, head="{").status, Status.FAIL)
        self.assertEqual(run({}, head=named({"gone.yml": "A"})).status, Status.FAIL)


# old file name (without .yml) -> (new file name, old display name)
RENAMED = {
    "repo-checks": ("pr-checks", "repo checks"),
    "changelog-fragments": ("pr-changelog-fragments", "changelog fragments"),
    "branch-policy": ("pr-branch-policy", "branch policy"),
    "secret-scan": ("security-secret-scan", "secret scan"),
    "botvaerk-merge-gate": ("merge-gate", "merge gate"),
    "qa-queue": ("merge-qa-queue", "qa queue"),
    "botvaerk-next-bot": ("merge-bot", "botvaerk next bot"),
    "refresh-prs": ("merge-refresh-prs", "refresh prs"),
    "toolkit-tag": ("release-toolkit-tag", "toolkit tag"),
    "botvaerk-branch-cleanup": ("chore-branch-cleanup", "botvaerk branch cleanup"),
    "flow-report": ("chore-flow-report", "flow report"),
    "stage-bot": ("chore-stage-bot", "stage bot"),
    "merge-gate": ("reusable-merge-gate", "merge gate"),
    "merge-bot": ("reusable-merge-bot", "merge bot"),
    "next-bot": ("reusable-merge-bot", "next bot"),
    "branch-cleanup": ("reusable-branch-cleanup", "branch cleanup"),
    "housekeeping": ("reusable-housekeeping", "housekeeping"),
    "monthly-cleanup": ("reusable-monthly-cleanup", "monthly cleanup"),
    "refresh-open-prs": ("reusable-refresh-open-prs", "refresh open prs"),
    "toolkit-pr": ("reusable-toolkit-pr", "toolkit pr"),
    "toolkit-doctor": ("reusable-toolkit-doctor", "toolkit doctor"),
    "wake-merge-bot": ("reusable-wake-merge-bot", "wake merge bot"),
}
# names that stay as file names (the old meaning is gone, a different workflow has the name now)
TAKEN_OVER = {new for new, _ in RENAMED.values()} & set(RENAMED)
# (file, text on the line, old name): that name on that line is a file in a DERIVED (caller) repo, not one of Botværk's own
DERIVED = (
    # any.context-lint's ignore_targets: file names in a caller project that docs mention
    *(('.botvaerk/config.json', '"any.context-lint"', old) for old in ("branch-policy", "flow-report", "stage-bot", "toolkit-pr")),
    ("examples/merge-bot/merge-bot-caller.yml", "saved in a project as", "merge-bot"),
    ("examples/refresh-open-prs/refresh-open-prs-caller.yml", "saved in a project as", "refresh-open-prs"),
    ("examples/refresh-open-prs/refresh-open-prs-caller.yml", "        repo-checks.yml", "repo-checks"),
    ("docs/branch-policy-setup.md", "to your project", "branch-policy"),
    ("docs/stage-bot/README.md", "to `.github/workflows/", "stage-bot"),
    ("docs/stage-bot/stage-bot.yml.example", "Template: copy to", "stage-bot"),
    ("docs/flow-report/README.md", "to `.github/workflows/", "flow-report"),
    ("docs/flow-report/flow-report.yml.example", "Template: copy to", "flow-report"),
    ("docs/flow-report/monthly-cleanup.yml.example", "Template: copy to", "monthly-cleanup"),
    ("toolkit/tests/test_merge_workflow.py", "next-bot", "next-bot"),
    # #393: any.rules-alive accepts the old call path for one release (remove these lines with it at 0.16.0)
    ("toolkit/botvaerk_checks/lib/rules.py", "toolkit-pr", "toolkit-pr"),
    ("toolkit/README.md", "the old remote path", "toolkit-pr"),
    ("toolkit/tests/test_any_rules_alive.py", "toolkit-pr", "toolkit-pr"),
    ("changelog.d/393-required-check-names.md", "old path", "toolkit-pr"),
)
EXCEPT_FILES = {"CHANGELOG.md", "changelog.d/386-workflow-namespace.md", "toolkit/tests/test_build_workflow_names.py",
                "toolkit/tests/test_migrate.py"}
EXCEPT_FOLDER = "toolkit/tests/fixtures/project-0.14.0/"  # a made-up caller project of before the renames


def tracked_texts():
    names = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True, text=True).stdout
    for path in filter(None, names.split("\0")):
        if path in EXCEPT_FILES or path.startswith(EXCEPT_FOLDER):
            continue
        try:
            yield path, read(path)
        except (UnicodeDecodeError, FileNotFoundError):
            continue


class NoOldReference(unittest.TestCase):
    def test_no_old_file_name_is_left(self):
        gone = sorted(set(RENAMED) - TAKEN_OVER, key=len, reverse=True)
        pattern = re.compile(r"(?<![\w.-])(%s)\\?\.yml(?![\w-]|\.example)" % "|".join(map(re.escape, gone)))
        hits = [f"{path}:{number}: {line.strip()}" for path, text in tracked_texts()
                for number, line in enumerate(text.split("\n"), 1)
                for old in pattern.findall(line)
                if not any(path == f and part in line and old == name for f, part, name in DERIVED)]
        self.assertEqual(hits, [])

    def test_taken_over_names_are_not_used_as_reusable_workflows(self):
        self.assertEqual(TAKEN_OVER, {"merge-gate", "merge-bot"})
        pattern = re.compile(r"botvaerk/\.github/workflows/(merge-gate|merge-bot)\.yml")
        self.assertEqual([p for p, t in tracked_texts() if pattern.search(t)], [])

    def test_no_old_display_name_names_a_workflow(self):
        old = {display for _, display in RENAMED.values()}
        for path, text in repo_workflows().items():
            doc = rules.load_workflow(text)
            self.assertNotIn(doc["name"], old, path)
            run_name = str(doc.get("run-name", "")).strip("\"'").lower()
            self.assertFalse(run_name.startswith(tuple(old)), f"{path} run-name")
        for path, text in tracked_texts():
            for phrase in ("botvaerk next bot", "botvaerk branch cleanup", "[repo checks](", '"toolkit tag"', "[stage bot runs]"):
                self.assertNotIn(phrase, text, path)

    def test_every_workflow_reference_in_the_workflows_resolves(self):
        texts = repo_workflows()
        names = {rules.load_workflow(t)["name"] for t in texts.values()}
        for path, text in texts.items():
            for listed in re.findall(r"(?m)^    workflows: \[(.*)\]", text):
                for name in re.findall(r'"([^"]+)"', listed):
                    self.assertIn(name, names, f"{path} workflow_run")
            refs = re.findall(r"uses: \./(\.github/workflows/[\w.-]+)", text)
            refs += [f"{WF_DIR}/{n}" for n in re.findall(r"(?m)^\s+(?:bot_workflow: )?([\w-]+\.yml)\s*$", text)]
            for ref in refs:
                self.assertIn(ref, texts, path)


if __name__ == "__main__":
    unittest.main()
