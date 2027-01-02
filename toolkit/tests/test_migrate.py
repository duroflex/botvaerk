"""The move from 0.14.0 to 1.0 (#541), on a made-up project of 0.14.0 that holds every old form."""
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

import botvaerk_migrate as migrate
from botvaerk_checks import doctor
from botvaerk_checks.api import Status
from botvaerk_checks.root import FsRoot

TOOLKIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(TOOLKIT)
sys.path.insert(0, os.path.join(REPO, "scripts"))
import public_surface  # noqa: E402  (says what marks a break)

FIXTURE = os.path.join(TOOLKIT, "tests", "fixtures", "project-0.14.0")
OLD, NEW = "1" * 40, "3" * 40
OLD_PIN = "ae51acbdb8dae82d434cdb83c25efb6bc9f0fc65"
USE = "duroflex/botvaerk/.github/workflows/"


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
        for hand in ("batch-merge.yml", "forge-seam-allowlist.json:1", "tools/check_api.py:2", "docs/merging.md:9", "docs/merging.md:5",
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
        self.assertEqual(config["allowed_files"][1], {"file": ".github/workflows/repo-checks.yml", "jobs": ["wake-merge-bot"]})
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
        changes = migrate.plan(self.root, use_git=False)
        self.assertFalse([p for p in changes[0] if "link" in p])

    def test_a_label_listed_under_both_names_keeps_the_old_one(self):
        text = '[{"name": "merge-red", "reader": "toolkit/a"},\n {"name": "next-red", "reader": "toolkit/b"}]\n'
        self.assertFalse(migrate.edit_files({".botvaerk/labels.json": text}, migrate.load_table()["migration"], NEW, None)[0]
                         [".botvaerk/labels.json"].edits)

    def test_errors_exit_2(self):
        for args in ((self.root,), (self.root, "--to", "v1.0.0"), (os.path.join(self.tmp, "none"), "--to", NEW)):
            self.assertEqual(run(*args)[0], 2, args)


def planned(files):
    """(files after the move, places by hand, old places) of a project made of `files`."""
    with tempfile.TemporaryDirectory() as tmp:
        for rel, text in files.items():
            os.makedirs(os.path.dirname(os.path.join(tmp, rel)), exist_ok=True)
            with open(os.path.join(tmp, rel), "w", encoding="utf-8") as f:
                f.write(text)
        changes, hand, old = migrate.plan(tmp, NEW, use_git=False)
    return {rel: changes.get(rel, (text, text))[1] for rel, text in files.items()}, [f"{i['where']} {i['what']}" for i in hand], old


class UnusualFiles(unittest.TestCase):
    def test_names_that_are_not_botvaerks_stay_and_are_listed(self):
        files = {".github/workflows/a.yml": f"""on: {{push: {{paths: ['services/next-bot/**']}}}}
jobs:
  x:
    uses: ./.github/workflows/reusable-next-bot.yml
  y:
    uses: acme/tools/.github/workflows/reusable-next-bot.yml@{OLD_PIN}
    with: {{revert_label: "next:reverted"}}
  next-report:
    runs-on: x
    steps:
      - run: npm run next-report && python3 -m botvaerk_next
""", ".github/workflows/reusable-next-bot.yml": "on: workflow_call\n",
                 "docs/a.md": "`services/next-bot/` `reusable-next-bot.yml` `npm run next-report`\n"}
        after, hand, old = planned(files)
        self.assertEqual(after, files)
        self.assertFalse(old)
        for place in (".github/workflows/a.yml:4", ".github/workflows/a.yml:11", "docs/a.md:1"):
            self.assertTrue([x for x in hand if x.startswith(place + " ")], place)

    def test_every_form_moves_the_name_and_the_pin_together(self):
        checkout = f"{{repository: duroflex/botvaerk, ref: {OLD_PIN}}}"
        files = {".github/workflows/a.yml": f"""jobs:
  a: {{uses: {USE}reusable-next-bot.yml@{OLD_PIN}, with: {{action: watch, toolkit_ref: {OLD_PIN}}}}}
  b:
    "uses": "{USE}reusable-next-bot.yml@v0.14.0"
    with:
      "toolkit_ref": "v0.14.0"
      action: queue
  c:
    steps:
      - uses: actions/checkout@v4
        with: {checkout}
""", ".github/actions/x/action.yml": f"runs:\n  using: composite\n  steps:\n    - uses: actions/checkout@v4\n      with: {checkout}\n"}
        after, _, old = planned(files)
        for rel, text in after.items():
            self.assertNotIn(OLD_PIN, text, rel)
            self.assertNotIn("v0.14.0", text, rel)
        self.assertNotIn("next-bot", after[".github/workflows/a.yml"])
        self.assertEqual(after[".github/workflows/a.yml"].count(NEW), 5)
        self.assertEqual(len(old), 4)  # a, b, c and the action

    def test_every_old_workflow_name_is_renamed_with_its_pin(self):
        names = migrate.load_table()["migration"]["workflows"]
        released = os.listdir(os.path.join(REPO, ".github", "workflows"))
        self.assertIn("toolkit-pr.yml", names)
        for old, new in names.items():
            with self.subTest(old):
                self.assertIn(new, released)
                after, _, _ = planned({".github/workflows/a.yml": f"jobs:\n  a:\n    uses: {USE}{old}@{OLD}\n"})
                self.assertIn(f"uses: {USE}{new}@{NEW}\n", after[".github/workflows/a.yml"])

    def test_one_run_does_everything_for_every_old_workflow_name(self):
        mig = migrate.load_table()["migration"]
        jobs = {rule["calls"]: (job, rule["new"]) for job, rule in mig["jobs"].items()}
        for old, new in mig["workflows"].items():
            with self.subTest(old):
                job, renamed = jobs.get(new, ("a", "a"))
                text = f"jobs:\n  {job}:\n    uses: {USE}{old}@{OLD}\n  z:\n    needs: [{job}]\n    runs-on: x\n"
                first = planned({".github/workflows/a.yml": text})[0]
                self.assertIn(f"  {renamed}:\n", first[".github/workflows/a.yml"])
                self.assertIn(f"needs: [{renamed}]", first[".github/workflows/a.yml"])
                self.assertEqual(planned(first)[0], first)

    def test_the_simple_merge_bot_by_its_first_name_is_left_and_listed(self):
        text = f"jobs:\n  a:\n    uses: {USE}merge-bot.yml@{OLD}\n"
        after, hand, old = planned({".github/workflows/a.yml": text})
        self.assertEqual(after[".github/workflows/a.yml"], text)
        self.assertTrue([x for x in hand if x.startswith(".github/workflows/a.yml:3 ") and "merge-bot-caller.yml" in x], hand)
        self.assertEqual(old, [".github/workflows/a.yml:3"])

    def test_what_cannot_move_as_a_whole_is_left_and_listed(self):
        call = f"    uses: {USE}reusable-next-bot.yml@{OLD_PIN}\n"
        for text in (f"jobs:\n  a:\n{call}    with:\n      toolkit_ref: ${{{{ vars.REF }}}}\n      action: queue\n",
                     f"x: &x 1\njobs:\n  a:\n{call}"):
            after, hand, _ = planned({".github/workflows/a.yml": text})
            self.assertEqual(after[".github/workflows/a.yml"], text)
            self.assertTrue(hand, text)

    def test_a_simple_merge_bot_call_is_never_moved_whatever_its_form(self):
        use = f"{USE}reusable-merge-bot.yml@{OLD_PIN}"
        for job in (f'\n    uses: {use}\n    with:\n      "target_branches": main\n      "required_checks": x\n',
                    f'\n    uses: {use}\n    with:\n      target_branches: main   # no action: needed\n',
                    f' {{uses: {use}, with: {{toolkit_ref: {OLD_PIN}, target_branches: main}}}}\n',
                    f'\n    uses: {use}\n'):
            config = json.dumps({"params": {"build.merge-bot-env-only": {"allowed_reusables": [use]}}})
            files = {".github/workflows/a.yml": "jobs:\n  a:" + job, ".botvaerk/config.json": config}
            after, hand, old = planned(files)
            self.assertEqual(after, files, job)
            self.assertTrue(hand, job)
            self.assertTrue(old, job)

    def test_doctor_counts_an_old_call_the_command_can_only_list(self):
        call = f"{USE}reusable-next-bot.yml@{OLD_PIN}"
        for text in (f"x: &x 1\njobs:\n  a:\n    uses: {call}\n", f"jobs:\n  a:\n    uses: >-\n      {call}\n",
                     f"jobs:\n  a:\n    uses: >-\n      {USE}reusable-toolkit-pr.yml@{OLD_PIN}\n",
                     f"x: &x 1\njobs:\n  a:\n    steps:\n      - with: {{repository: duroflex/botvaerk, ref: {OLD_PIN}}}\n"):
            after, hand, old = planned({".github/workflows/a.yml": text})
            self.assertEqual(after[".github/workflows/a.yml"], text)
            self.assertTrue(old and hand, text)
        self.assertFalse(planned({".github/workflows/a.yml": f"x: &x 1\njobs:\n  a:\n    uses: {USE}reusable-merge-bot.yml@{NEW}\n"})[2])

    def test_each_place_is_listed_once_and_only_the_first_version_in_a_comment_moves(self):
        _, hand, _ = planned({".github/workflows/a.yml": f"jobs:\n  a:\n    uses: {USE}reusable-next-bot.yml@{OLD_PIN}\n"
                              "    with: {toolkit_ref: '${{ vars.REF }}'}\n",
                              "tools/x.py": "from botvaerk_next import mint_app_token\nfrom botvaerk_next.plan import x\n"})
        places = [x.split(" ")[0] for x in hand if ":" in x.split(" ")[0]]
        self.assertEqual(len(places), len(set(places)), hand)
        f = migrate.edit_files({".github/workflows/a.yml": f"jobs:\n  a:\n    uses: {USE}reusable-toolkit-pr.yml@{OLD_PIN} # 0.14.0, was 0.13.2\n"},
                               migrate.load_table()["migration"], NEW, "1.0.0")[0][".github/workflows/a.yml"]
        self.assertIn("# v1.0.0, was 0.13.2", f.result())

    def test_the_other_things_that_need_a_hand(self):
        _, hand, _ = planned({".botvaerk/labels.json": '[{"name": "flow-report"}]\n',
                              ".github/workflows/a.yml": "on: {push: {branches-ignore: ['next-bot/**']}}\njobs:\n  a:\n"
                              "    runs-on: x\n    steps:\n      - run: make | tee log\n",
                              "run.sh": "python3 scripts/flow_report.py --dry-run\n"})
        self.assertTrue([x for x in hand if "pipefail" in x])
        self.assertTrue([x for x in hand if x.startswith(".botvaerk/labels.json:1 remove the label flow-report")])
        self.assertTrue([x for x in hand if x.startswith("run.sh:1 drop --dry-run")])


def breaking_issues():
    """The issue numbers of every breaking line: changelog.d, and CHANGELOG.md after 0.14.0."""
    lines = []
    folder = os.path.join(REPO, "changelog.d")
    for name in sorted(os.listdir(folder)):
        if name != "README.md":
            lines += public_surface.breaking_lines(read(folder, name))
    after = read(REPO, "CHANGELOG.md").split("\n## 0.14.0")[0]
    for section in re.split(r"\n(?=##+ )", after):
        if section.startswith("### Breaking"):
            lines += [x for x in section.splitlines() if x.startswith("- ")]
    lines += public_surface.breaking_lines(after)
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
        # these are covered by code (protected_paths, build.pipefail) or share the entry of the issue named in their reason
        shared = {n for n, (_, reason) in table["breaking"].items() if re.search(r"same .*#\d+", reason)}
        self.assertFalse({n for n, (how, _) in table["breaking"].items() if how == "hand"} - told - shared - {"403", "404", "523"})


if __name__ == "__main__":
    unittest.main()
