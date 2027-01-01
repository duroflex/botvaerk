"""The move from 0.14.0 to 1.0 (#541), on a made-up project of 0.14.0 that holds every old form."""
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

import botvaerk_migrate as migrate
from botvaerk_checks import doctor
from botvaerk_checks.api import Status
from botvaerk_checks.root import FsRoot

TOOLKIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(TOOLKIT)
FIXTURE = os.path.join(TOOLKIT, "tests", "fixtures", "project-0.14.0")
OLD, NEW = "1" * 40, "3" * 40


def read(*path):
    with open(os.path.join(*path), encoding="utf-8") as f:
        return f.read()


def git(root, *args):
    subprocess.run(["git", "-C", root, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", *args],
                   check=True, capture_output=True)


def run(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = migrate.main(list(args))
    return code, out.getvalue()


class Project(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        self.root = os.path.join(self.tmp, "project")
        shutil.copytree(FIXTURE, self.root)
        git(self.root, "init", "-q")
        self.commit()

    def commit(self):
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "x", "--allow-empty")

    def old_names_finding(self):
        rows = doctor.diagnose(FsRoot(self.root), read(self.root, ".botvaerk", "manifest.json"))
        self.assertFalse([r for r in rows if r.status is Status.FAIL and r.check_id != "doctor.inventory"], rows)
        return next((r for r in rows if r.check_id == "doctor.old-names"), None)

    def test_dry_run_write_and_second_run(self):
        before = read(self.root, ".github/workflows/next-bot.yml")
        code, out = run(self.root, "--to", NEW, "--version", "1.0.0")
        self.assertEqual(code, 1, out)
        self.assertIn(f"+    uses: \"duroflex/botvaerk/.github/workflows/reusable-merge-bot.yml@{NEW}\"", out)
        self.assertEqual(read(self.root, ".github/workflows/next-bot.yml"), before)
        code, out = run(self.root, "--to", NEW, "--version", "1.0.0", "--write")
        self.assertEqual(code, 0, out)
        for hand in ("batch-merge.yml", "forge-seam-allowlist.json:1", "tools/check_api.py:2", "docs/merging.md:9",
                     "rename the labels", "`/ next bot`", "reinstall the guard"):
            self.assertIn(hand, out)
        wf = os.path.join(self.root, ".github", "workflows")
        self.assertIn(f"toolkit_ref: '{NEW}'", read(wf, "next-bot.yml"))
        self.assertIn(f"          ref: {NEW}\n", read(wf, "repo-checks.yml"))
        self.assertIn("actions/checkout@" + "2" * 40, read(wf, "repo-checks.yml"))
        self.assertIn(f"{NEW}  # v1.0.0", read(wf, "refresh-open-prs.yml"))
        self.assertIn(OLD, read(wf, "batch-merge.yml"))  # the simple bot keeps working until replaced
        self.assertNotIn(NEW, read(wf, "batch-merge.yml"))
        config = json.loads(read(self.root, ".botvaerk/config.json"))["params"]["build.merge-bot-env-only"]
        self.assertEqual(config["allowed_files"][1], {"file": ".github/workflows/reusable-merge-bot.yml", "jobs": ["merge"]})
        self.assertEqual(config["allowed_reusables"], [f"duroflex/botvaerk/.github/workflows/reusable-merge-bot.yml@{NEW}"])
        doc = read(self.root, "docs/merging.md")
        self.assertIn("The next bot lands", doc)  # prose is the project's own
        self.assertIn("python3 -m botvaerk_next\n```", doc)  # a code block is reported, not changed
        self.commit()
        code, out = run(self.root, "--to", NEW)
        self.assertEqual(code, 0, out)
        self.assertIn("Nothing to do in the files.", out)
        self.assertNotIn("rename the labels", out)

    def test_doctor_names_the_command_until_the_old_names_are_gone(self):
        row = self.old_names_finding()
        self.assertEqual(row.status, Status.WARN)
        self.assertIn("botvaerk_migrate . --to", row.findings[0])
        self.assertEqual(run(self.root, "--to", NEW, "--write")[0], 0)
        self.assertIn("batch-merge.yml", self.old_names_finding().findings[0])
        os.remove(os.path.join(self.root, ".github/workflows/batch-merge.yml"))  # replaced by hand
        self.assertIsNone(self.old_names_finding())

    def test_a_dirty_tree_is_refused_and_force_overrides(self):
        with open(os.path.join(self.root, "new.txt"), "w") as f:
            f.write("x")
        self.assertEqual(run(self.root, "--to", NEW, "--write")[0], 2)
        self.assertEqual(run(self.root, "--to", NEW, "--write", "--force")[0], 0)

    def test_links_out_of_the_project_are_not_followed(self):
        outside = os.path.join(self.tmp, "outside")
        os.mkdir(outside)
        target = os.path.join(outside, "x.md")
        with open(target, "w") as f:
            f.write("`next-red`\n")
        os.symlink(target, os.path.join(self.root, "docs", "linked.md"))
        os.symlink(outside, os.path.join(self.root, "linkdir"))
        self.commit()
        code, out = run(self.root, "--to", NEW, "--write")
        self.assertEqual(code, 0, out)
        self.assertIn("docs/linked.md", out)
        self.assertEqual(read(target), "`next-red`\n")
        changes, _ = migrate.plan(self.root, use_git=False)
        self.assertFalse([p for p in changes if "link" in p])

    def test_a_label_listed_under_both_names_keeps_the_old_one(self):
        text = '[{"name": "merge-red"},\n {"name": "next-red"}]\n'
        self.assertEqual(migrate.edit_config(text, migrate.load_table(), None, False), text)

    def test_errors_exit_2(self):
        for args in ((self.root,), (self.root, "--to", "v1.0.0"), (os.path.join(self.tmp, "none"), "--to", NEW)):
            self.assertEqual(run(*args)[0], 2, args)


def breaking_issues():
    """The issue numbers of every breaking line: changelog.d, and CHANGELOG.md after 0.14.0."""
    lines = []
    folder = os.path.join(REPO, "changelog.d")
    for name in sorted(os.listdir(folder)):
        if name != "README.md":
            lines += [x for x in read(folder, name).splitlines() if "**Breaking" in x]
    after = read(REPO, "CHANGELOG.md").split("\n## 0.14.0")[0]
    for section in re.split(r"\n(?=##+ )", after):
        if section.startswith("### Breaking"):
            lines += [x for x in section.splitlines() if x.startswith("- ")]
    lines += [x for x in after.splitlines() if "**Breaking**" in x]
    out = {}
    for line in lines:
        found = re.search(r"\((#\d+(?:, #\d+)*)\)", line)
        for number in re.findall(r"\d+", found[1]) if found else [""]:
            out[number] = line
    return out


class EveryBreakingChange(unittest.TestCase):
    def test_has_an_entry_in_the_table(self):
        table = migrate.load_table()["migration"]
        missing = {n or "no issue number": line[:90] for n, line in breaking_issues().items() if n not in table["breaking"]}
        self.assertFalse(missing, "add each to migration.breaking in toolkit/renames.json: auto, hand or nothing, with a reason")

    def test_a_hand_entry_says_something_to_the_user(self):
        table = migrate.load_table()["migration"]
        told = {d["issue"] for d in [*table["by_hand"], *table["after"], table["simple"]]}
        for number, (how, reason) in table["breaking"].items():
            self.assertIn(how, ("auto", "hand", "nothing"), number)
            self.assertTrue(reason.strip(), number)
        # these are covered by code (protected_paths) or share the entry of the issue named in their reason
        shared = {n for n, (_, reason) in table["breaking"].items() if re.search(r"same .*#\d+", reason)}
        self.assertFalse({n for n, (how, _) in table["breaking"].items() if how == "hand"} - told - shared - {"403", "523"})


if __name__ == "__main__":
    unittest.main()
