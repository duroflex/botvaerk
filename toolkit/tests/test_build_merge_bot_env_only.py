import difflib
import json
import os
import re
import tempfile
import unittest

from botvaerk_checks import runner
from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_merge_bot_env_only import MergeBotEnvOnly, _before, pin_problems
from botvaerk_checks.config import Config, Profile
from botvaerk_checks.context.fixture import FixtureContext
from botvaerk_merge.pr_rules import PROTECTED_PREFIXES

W = ".github/workflows/"
BOT = W + "bot.yml"
NEW = W + "new.yml"
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")


def read(path):
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        return f.read()


def wf(env="", extra="", jobs=""):
    return f"name: x\non: push\n{extra}jobs:\n  a:\n    runs-on: x\n{env}    steps:\n      - run: echo hi\n{jobs}"


def allow(path=BOT, *jobs):
    return {"file": path, "jobs": list(jobs or ("a",))}


SHA1, SHA2, SHA3 = "1" * 40, "2" * 40, "3" * 40
TK = "duroflex/botvaerk/.github/workflows/reusable-merge-bot.yml@"


def call(uses="./.github/workflows/reusable-merge-bot.yml", ref="main", extra="", top="", on="workflow_dispatch"):
    """A caller whose job `a` hands the environment to a reusable workflow, as the merge bot's own callers do."""
    toolkit = f"      toolkit_ref: {ref}\n" if ref else ""
    return (f"name: x\non:\n  {on}:\n{top}jobs:\n  a:\n    uses: {uses}\n    secrets:\n      k: ${{{{ secrets.K }}}}\n"
            f"{extra}    with:\n      push_environment: merge-bot\n{toolkit}")


def patch_of(old, new):
    """The diff as GitHub gives it: hunks only, with the marker for a missing last newline."""
    lines = difflib.unified_diff(old.splitlines(True), new.splitlines(True))
    return "".join(l if l.endswith("\n") else l + "\n\\ No newline at end of file\n" for l in list(lines)[2:]).rstrip("\n")


def steps_job(more=""):
    """A job `a` that runs steps with the key, as the reusable merge bot does."""
    return ("name: x\non:\n  workflow_call:\njobs:\n  a:\n    environment: merge-bot\n    runs-on: x\n    steps:\n"
            f"      - uses: actions/checkout@{SHA1} # v1\n        with:\n          ref: main\n"
            "      - name: Run\n        env:\n          K: ${{ secrets.K }}\n        run: |\n          bot run\n" + more)


def run(head, base=None, params=None, path=NEW, changes=None, reach=None):
    params = {"allowed_files": [allow()]} if params is None else params
    ctx = FixtureContext({"changed_files": [path], "files": {path: head} if head is not None else {},
                          "pr_file_changes": changes or [],
                          "reachable": {f"duroflex/botvaerk@{key}": on for key, on in (reach or {}).items()}})
    with tempfile.TemporaryDirectory() as d:
        if base is not None:
            os.makedirs(os.path.join(d, W))
            with open(os.path.join(d, path), "w", encoding="utf-8") as f:
                f.write(base)
        view = runner.TrustedView(ctx, Config({"params": {"build.merge-bot-env-only": params}}), Profile(""), trusted_dir=d)
        return MergeBotEnvOnly().run(view)


class MergeBotEnvOnlyTest(unittest.TestCase):
    def assertFails(self, *texts, **kw):
        for text in texts:
            with self.subTest(text=text):
                r = run(text, **kw)
                self.assertEqual(r.status, Status.FAIL, r.findings)

    def assertPasses(self, *texts, **kw):
        for text in texts:
            with self.subTest(text=text):
                r = run(text, **kw)
                self.assertEqual(r.status, Status.PASS, r.findings)

    def test_allowed_file_passes(self):
        self.assertPasses(call(), call(ref=None), path=BOT)

    def test_disallowed_file_fails(self):
        r = run(wf("    environment: merge-bot\n"))
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn(f"{NEW} job a: environment is merge-bot", r.findings[0])
        self.assertFails(wf("    environment: ' Merge-Bot '\n"), wf('    "environment": "merge-bot"  # x\n'),
                         wf("    Environment: MERGE-BOT\n"), wf("    environment: >-\n      merge-bot\n"),
                         "\ufeff" + wf("    environment: merge-bot\n"))

    def test_mapping_form_fails(self):
        self.assertFails(wf("    environment:\n      name: merge-bot\n      url: x\n"),
                         wf("    environment:\n      url: x\n      Name: merge-bot\n"),
                         wf("    environment: {name: merge-bot}\n"), wf("    environment:\n      url: x\n"),
                         wf("    environment:\n      - merge-bot\n"))

    def test_expression_fails(self):
        self.assertFails(wf("    environment: ${{ vars.E }}\n"), wf("    environment:\n      name: ${{ inputs.e }}\n"),
                         wf("    environment:\n"))

    def test_push_environment(self):
        call = "on: push\njobs:\n  a:\n    uses: ./.github/workflows/reusable-merge-bot.yml\n    with:\n      push_environment: {}\n"
        self.assertFails(call.format("merge-bot"), call.format("${{ vars.E }}"), call.format("x").replace(
            "with:\n      push_environment: x", "with: {push_environment: merge-bot}"))
        self.assertPasses(call.format("staging"), call.format("''"))

    def test_other_environments_pass(self):
        self.assertPasses(wf(), wf("    environment: production\n"), wf("    environment:\n      name: staging\n"),
                          wf("    # environment: merge-bot\n"))

    def test_malformed_and_unreadable_fail_closed(self):
        env = "    environment: merge-bot\n"
        self.assertFails(
            "jobs: [\n", "not yaml at all\n", "on: push\n", "jobs: {a: {environment: merge-bot}}\n",
            "jobs:\n  a: {environment: merge-bot}\n", "x: &e merge-bot\njobs:\n  a:\n    environment: *e\n",
            wf() + "---\n" + wf(env), wf("    environment: a\n    environment: merge-bot\n"),
            # a quote or bracket left open, to make the reader and YAML disagree about where a job starts
            wf("    if: 'x''\n  z: |\n      '\n" + env), wf("    if: [a,\n  z: |\n      ]\n" + env),
            wf("    if: ['a'',\n  z: |\n      ']\n" + env),
            wf(extra="x:\n  - - 'a\n  y: |\n    '\n"))
        r = run(None)
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("cannot be read", r.findings[0])

    def test_unchanged_job_is_not_judged(self):
        base = wf("    environment: ${{ inputs.e }}\n")
        other = "  b:\n    runs-on: x\n"
        self.assertPasses(base, base + other, "# top\n" + base, base=base)
        self.assertFails(base + "  b:\n    runs-on: x\n    environment: merge-bot\n",
                         base.replace("echo hi", "echo ${{ secrets.K }}"),
                         base.replace("jobs:", "env:\n  BASH_ENV: x\njobs:"), base=base)
        self.assertFails(base, base="not yaml\n")

    def test_indentation_change_inside_a_script_counts(self):
        base = wf("    environment: merge-bot\n").replace("run: echo hi", "run: |\n          if x:\n            y()\n          z()")
        self.assertPasses(base, base=base)
        self.assertFails(base.replace("          z()", "            z()"), base=base)

    def test_unchanged_workflows_and_removed_files(self):
        r = run("x", path="src/a.py")
        self.assertEqual(r.status, Status.SKIP)
        r = run(None, changes=[{"filename": NEW, "status": "removed"}])
        self.assertEqual(r.status, Status.SKIP)

    def test_only_the_listed_job_of_an_allowed_file(self):
        env = "    environment: merge-bot\n"
        other = wf(env, jobs="  b:\n    runs-on: x\n" + env)
        r = run(other, base=wf(env), path=BOT)
        self.assertEqual((r.status, len(r.findings)), (Status.FAIL, 1), r.findings)
        self.assertIn(f"{BOT} job b: environment is merge-bot", r.findings[0])
        self.assertFails(wf(jobs="  b:\n    uses: ./.github/workflows/r.yml\n    with:\n      push_environment: merge-bot\n"),
                         base=wf(), path=BOT)
        self.assertPasses(wf(env, jobs="  b:\n    runs-on: x\n"), base=wf(env), path=BOT)
        self.assertFails(wf(env), path=NEW)

    def test_allowed_call_job_shape(self):
        base = call()
        self.assertPasses(call(extra="    if: true\n    needs: [b]\n"), base=base, path=BOT)
        bad = (call(ref="my-branch"), call(ref="${{ github.sha }}"), call(ref=SHA1),
               call(extra="    steps:\n      - run: echo ${{ secrets.K }}\n"), call(extra="    runs-on: x\n"),
               call(extra="    environment: merge-bot\n"), call().replace("    secrets:\n      k: ${{ secrets.K }}\n",
                                                                          "    secrets: inherit\n"),
               call().replace("toolkit_ref: main", "Toolkit_Ref: x"),
               call().split("    with:")[0] + "    with: {toolkit_ref: x}\n")
        self.assertFails(*bad, base=base, path=BOT)
        self.assertFails(call(ref="my-branch"), path=BOT)   # without a base copy too

    def test_call_job_keeps_the_toolkit_ref_of_the_base_job(self):
        pin = TK + SHA1
        params = {"allowed_files": [allow()], "allowed_reusables": [pin]}
        for base, gone in ((call(), call(ref="")), (call(pin, SHA1), call(pin, ""))):
            with self.subTest(base=base):
                self.assertFails(gone, gone.split("    with:")[0], base=base, path=BOT, params=params)
                self.assertPasses(base.replace("push_environment: merge-bot\n", "push_environment: merge-bot\n      x: y\n"),
                                  base=base, path=BOT, params=params)
        self.assertPasses(call(ref="", extra="    if: true\n"), base=call(ref=""), path=BOT)   # the base job has none either

    def test_call_job_with_two_refs_in_uses_fails(self):
        pin = TK + SHA1
        params = {"allowed_files": [allow()], "allowed_reusables": [pin]}
        for ref in ("main", SHA1):
            with self.subTest(ref=ref):
                self.assertFails(call(ref=ref, extra=f"    Uses: {pin}\n"), path=BOT, params=params)

    def test_path_entry_accepts_a_re_pin_to_a_commit_on_main(self):
        path = TK[:-1]
        params = {"allowed_files": [allow()], "allowed_reusables": [path]}
        base = call(TK + SHA1, SHA1)
        reach = {SHA2: True, f"{SHA1}...{SHA2}": False}
        self.assertPasses(call(TK + SHA2, SHA2), base=base, path=BOT, params=params, reach=reach)
        self.assertFails(call(TK + SHA2, SHA1), call(TK + SHA2, "main"), call(TK + SHA2, ""), call(TK + "main", "main"),
                         call(TK + SHA2[:7], SHA2[:7]), call(TK.replace("merge-bot", "other") + SHA2, SHA2),
                         base=base, path=BOT, params=params, reach=reach)
        for unconfirmed in ({**reach, SHA2: False}, {f"{SHA1}...{SHA2}": False}):   # not on main, or the API cannot say
            with self.subTest(reach=unconfirmed):
                r = run(call(TK + SHA2, SHA2), base=base, path=BOT, params=params, reach=unconfirmed)
                self.assertEqual(r.status, Status.FAIL)
                self.assertIn("not confirmed to be on main of duroflex/botvaerk", r.findings[0])

    def test_path_entry_holds_for_jobs_that_are_not_listed(self):
        path = "duroflex/botvaerk/.github/workflows/reusable-merge-gate.yml"
        job = f"on: push\njobs:\n  a:\n    uses: {path}@{SHA2}\n"
        ref = "    with:\n      toolkit_ref: {}\n"
        params = {"allowed_files": [], "allowed_reusables": [path]}
        self.assertPasses(job, job + ref.format(SHA2), params=params, reach={SHA2: True})
        self.assertFails(job + ref.format(SHA1), job + ref.format("main"), job + "    with: {toolkit_ref: x}\n",
                         params=params, reach={SHA2: True})
        self.assertFails(job, params=params, reach={SHA2: False})

    def test_a_toolkit_pin_only_moves_forward(self):
        def pins(uses=SHA2, ref=None, checkouts=(), job="a"):
            out = f"on: push\njobs:\n  {job}:\n"
            if uses:
                return out + f"    uses: {TK}{uses}\n    with:\n      toolkit_ref: {ref or uses}\n"
            return out + "    runs-on: x\n    steps:\n" + "".join(
                f"      - uses: actions/checkout@{SHA1}\n        with:\n          repository: duroflex/botvaerk\n"
                f"          ref: {sha} # c\n" for sha in checkouts)

        def steps(*shas, job="a"):
            return pins(None, checkouts=shas, job=job)

        # SHA1 is older than SHA2, SHA2 older than SHA3
        order = [SHA1, SHA2, SHA3]
        reach = {f"{b}...{a}": order.index(a) < order.index(b) for a in order for b in order if a != b}
        reach |= {sha: True for sha in order}
        params = {"allowed_files": [], "allowed_reusables": [TK[:-1]]}
        kw = {"params": params, "reach": reach}
        for make in (pins, steps):
            with self.subTest(make=make.__name__):
                self.assertPasses(make(SHA2), make(SHA3), base=make(SHA2), **kw)
                r = run(make(SHA1), base=make(SHA2), **kw)
                self.assertEqual(r.status, Status.FAIL)
                self.assertIn(f"{NEW} job a: pins the toolkit at {SHA1}, which is older than {SHA2}", r.findings[0])
                self.assertNotIn("environment", r.findings[0])
                for unknown in ({SHA1: True}, {f"{SHA2}...{SHA1}": None, SHA1: True}):
                    r = run(make(SHA1), base=make(SHA2), params=params, reach=unknown)
                    self.assertEqual(r.status, Status.FAIL)
                    self.assertIn("not confirmed to be as new as", r.findings[0])
        # each of uses, toolkit_ref and checkout on its own
        self.assertFails(pins(SHA2, SHA1), pins(SHA1, SHA2), base=pins(SHA2), **kw)
        r = run(pins(SHA2, SHA1), base=pins(SHA2), **kw)   # the older toolkit_ref is named, not only the mismatch
        self.assertIn(f"pins the toolkit at {SHA1}", " ".join(r.findings))
        # an older pin kept beside the common one: unchanged, moved, repeated
        both = steps(SHA2, SHA1)
        self.assertPasses(both, both + "# c\n", steps(SHA3, SHA1), steps(SHA1, SHA2), steps(SHA2, SHA1, SHA1),
                          base=both, **kw)
        self.assertFails(steps(SHA1, SHA1), base=both, **kw)
        # a job that the base does not have is compared with every pin in the file, and may repeat one
        base = steps(SHA1, SHA3)
        self.assertPasses(steps(SHA1, job="b"), steps(SHA3, job="b"), base=base, **kw)
        self.assertFails(steps(SHA2, job="b"), base=base, **kw)
        self.assertFails(pins(SHA1, job="b"), base=pins(SHA2), **kw)
        # nothing to compare with: no base copy, no pin of the same thing on base, an unreadable base
        self.assertPasses(pins(SHA1), **kw)
        for base in (wf(), steps(SHA2), "not yaml\n"):
            self.assertPasses(pins(SHA1), base=base, **kw)

    def test_only_the_prs_own_pin_change_is_judged(self):
        start = call(TK + SHA1, SHA1)
        base = call(TK + SHA2, SHA2)   # the base has moved on since the branch started from SHA1
        params = {"allowed_files": [], "allowed_reusables": [TK[:-1]]}
        reach = {SHA1: True, SHA2: True, SHA3: True, f"{SHA2}...{SHA1}": True, f"{SHA2}...{SHA3}": False}

        def pins(head, patch):
            changes = [{"filename": NEW, "status": "modified", **({"patch": patch} if patch else {})}]
            return " ".join(run(head, base=base, params=params, reach=reach, changes=changes).findings)

        commented = start + "# c\n"
        for head in (commented, commented.rstrip("\n")):
            self.assertNotIn("toolkit at", pins(head, patch_of(start, head)))
        self.assertNotIn("toolkit at", pins(start, patch_of(start.rstrip("\n"), start)))
        forward = call(TK + SHA3, SHA3)
        self.assertNotIn("toolkit at", pins(forward, patch_of(start, forward)))
        self.assertIn("not a 40 hex sha", pins(call(TK + "main", "main"), patch_of(start, call(TK + "main", "main"))))
        # no patch, or one that does not fit the head: every difference from the base copy counts
        for patch in (None, "@@ -1 +1 @@\n-x\n+y", "@@ -1,2 +1,2 @@\n name: x", "@@ -99,0 +99 @@\n+# c", "junk",
                      patch_of(start, commented) + "\n@@ -1 +1 @@\n name: x",
                      patch_of(start, start + "# another head\n")):
            with self.subTest(patch=patch):
                self.assertIn("older than", pins(commented, patch))

    def test_a_branch_behind_a_re_pin_is_judged_only_on_what_it_changed(self):
        def jobs(a, b, note=""):
            steps = "".join(f"      - run: echo {i}\n" for i in range(9))
            return "on: push\njobs:\n" + "".join(
                f"  {name}:\n    uses: {TK}{sha}\n    with:\n      toolkit_ref: {sha}\n  {name}x:\n    runs-on: x\n"
                f"    steps:\n{steps}" for name, sha in (("a", a), ("b", b))) + note

        params = {"allowed_files": [], "allowed_reusables": [TK[:-1]]}
        reach = {SHA1: True, SHA2: True, SHA3: True, f"{SHA1}...{SHA2}": False, f"{SHA3}...{SHA2}": True}
        start, head = jobs(SHA1, SHA1), jobs(SHA2, SHA1, "# c\n")   # two hunks
        patch = patch_of(start, head)
        self.assertGreater(patch.count("@@ -"), 1)
        changes = [{"filename": NEW, "status": "modified", "patch": patch}]
        r = run(head, base=jobs(SHA1, SHA3), params=params, reach=reach, changes=changes)
        self.assertNotIn("toolkit at", " ".join(r.findings))

    def test_swapped_paths_and_refs_are_changes(self):
        def job(*steps):
            return "on: push\njobs:\n  a:\n    runs-on: x\n    steps:\n" + "".join(
                f"      - uses: actions/checkout@{SHA1}\n        with:\n          repository: duroflex/botvaerk\n"
                f"          ref: {sha}\n          path: {path}\n" for sha, path in steps)

        kw = {"params": {"allowed_files": []}, "reach": {SHA1: True, SHA2: True, f"{SHA2}...{SHA1}": True,
                                                          f"{SHA1}...{SHA2}": False}}
        base = job((SHA2, "x"), (SHA1, "y"))
        for head in (job((SHA2, "y"), (SHA1, "x")), job((SHA1, "x"), (SHA2, "y"))):
            with self.subTest(head=head):
                changes = [{"filename": NEW, "status": "modified", "patch": patch_of(base, head)}]
                r = run(head, base=base, changes=changes, **kw)
                self.assertIn("older than", " ".join(r.findings))

    def test_a_changed_pin_is_on_the_toolkits_main(self):
        params = {"allowed_files": [], "allowed_reusables": [TK[:-1]]}
        base, head = call(TK + SHA1, SHA1), call(TK + SHA2, SHA2)
        for known in ({SHA2: False}, {}):
            reach = {SHA1: True, f"{SHA1}...{SHA2}": False, **known}
            r = run(head, base=base, params=params, reach=reach)
            self.assertIn(f"pins the toolkit at {SHA2}, which is not confirmed to be on main", " ".join(r.findings))
        added = [{"filename": NEW, "status": "added", "patch": patch_of("", head)}]
        self.assertIn("not confirmed to be on main", " ".join(run(head, params=params, changes=added).findings))
        unchanged = head + "# c\n"   # the pins the PR leaves alone are not asked about
        changes = [{"filename": NEW, "status": "modified", "patch": patch_of(head, unchanged)}]
        self.assertPasses(unchanged, base=head, params=params, changes=changes)

    def test_a_changed_toolkit_checkout_is_not_in_flow_style(self):
        def job(ref, note=""):
            return (f"on: push\njobs:\n  a:\n    runs-on: x\n    steps:\n      - uses: actions/checkout@{SHA1}\n"
                    f"        with: {{repository: duroflex/botvaerk, ref: {ref}}}\n{note}")

        kw = {"params": {"allowed_files": []}}
        self.assertIn("flow style", " ".join(run(job("main"), base=job(SHA1), **kw).findings))
        self.assertPasses(job(SHA1, "# c\n"), base=job(SHA1), **kw)

    def test_a_pin_is_not_swapped_for_a_name(self):
        def job(uses=SHA2, ref=SHA2, checkout=SHA2):
            return (f"on: push\njobs:\n  a:\n    uses: {TK}{uses}\n" + (f"    with:\n      toolkit_ref: {ref}\n" if ref else "")
                    + "  b:\n    runs-on: x\n    steps:\n      - uses: actions/checkout@v4\n        with:\n"
                    + "          repository: Duroflex/Botvaerk\n" + (f"          ref: {checkout}\n" if checkout else ""))

        kw = {"params": {"allowed_files": [], "allowed_reusables": [TK[:-1]]}, "reach": {SHA2: True}}
        for other in ("main", "v1", "${{ inputs.ref }}", SHA2[:7]):
            for head in (job(uses=other), job(ref=other), job(checkout=other)):
                with self.subTest(head=head):
                    self.assertIn("not a 40 hex sha", " ".join(run(head, base=job(), **kw).findings))
        for head in (job(ref=None), job(checkout=None)):
            self.assertIn("with no ref", " ".join(run(head, base=job(), **kw).findings))
        for base in (job(uses="main", ref="main", checkout="main"), None):   # no sha on base to compare with
            self.assertNotIn("moves forward", " ".join(run(job(uses="main", ref="main", checkout=""), base=base, **kw).findings))

    def test_the_case_of_the_repository_and_the_sha_does_not_matter(self):
        new, old = "a" * 40, "b" * 40
        mixed = TK.replace("duroflex/botvaerk", "DuroFlex/BotVaerk") + old.upper()
        head = f"on: push\njobs:\n  a:\n    uses: {mixed}\n"   # `uses:` alone, without toolkit_ref
        changes = [{"filename": NEW, "status": "modified", "patch": f"@@ -1 +1 @@\n+    uses: {mixed}"}]
        r = run(head, base=f"on: push\njobs:\n  a:\n    uses: {TK}{new}\n", reach={f"{new}...{old}": True}, changes=changes)
        self.assertIn(f"pins the toolkit at {old}, which is older than {new}", " ".join(r.findings))

    def test_each_checkout_step_keeps_its_own_pin(self):
        def job(*steps):
            return "on: push\njobs:\n  a:\n    runs-on: x\n    steps:\n" + "".join(
                (f"      - name: {name}\n        uses" if name else "      - uses") + f": actions/checkout@{SHA1}\n"
                f"        with:\n          repository: duroflex/botvaerk\n          ref: {sha}\n"
                + (f"          path: {path}\n" if path else "") for sha, path, name in steps)

        order = [SHA1, SHA2, SHA3]
        reach = {f"{b}...{a}": order.index(a) < order.index(b) for a in order for b in order if a != b}
        reach |= {sha: True for sha in order}
        kw = {"params": {"allowed_files": []}, "reach": reach}
        for x, y in ((("x", ""), ("y", "")), (("", "one"), ("", "two"))):   # told apart by path, or by name
            with self.subTest(x=x, y=y):
                base = job((SHA3, *x), (SHA1, *y))
                self.assertPasses(job((SHA1, *y), (SHA3, *x)), job((SHA3, *x), (SHA2, *y)), base=base, **kw)
                for head in (job((SHA2, *x), (SHA2, *y)), job((SHA1, *x), (SHA3, *y)), job((SHA3, *y), (SHA1, *x))):
                    r = run(head, base=base, **kw)
                    self.assertEqual(r.status, Status.FAIL, head)
        # a step whose path changes is still the same pin
        self.assertFails(job(("main", "y", "")), base=job((SHA2, "x", "")), **kw)

    def test_a_renamed_workflow_keeps_its_pins(self):
        old = W + "old.yml"
        base = call(TK + SHA2, SHA2)
        ctx = FixtureContext({"changed_files": [NEW, old], "files": {NEW: call(TK + SHA1, SHA1)},
                              "trusted_files": {old: base},
                              "pr_file_changes": [{"filename": NEW, "status": "renamed", "previous_filename": old}],
                              "reachable": {f"duroflex/botvaerk@{SHA1}": True,
                                            f"duroflex/botvaerk@{SHA2}...{SHA1}": True}})
        ctx.config = Config({"params": {"build.merge-bot-env-only": {"allowed_files": [allow(NEW)],
                                                                     "allowed_reusables": [TK[:-1]]}}})
        r = MergeBotEnvOnly().run(ctx)
        self.assertEqual(r.status, Status.FAIL, r.findings)
        self.assertTrue(any("older than" in f for f in r.findings), r.findings)

    def test_keys_that_differ_only_by_case_are_refused(self):
        head = (f"on: push\njobs:\n  a:\n    runs-on: x\n    steps:\n      - uses: actions/checkout@{SHA1}\n"
                f"        with:\n          repository: duroflex/botvaerk\n          ref: {SHA2}\n")
        kw = {"params": {"allowed_files": []}, "reach": {SHA1: True, SHA2: True}}
        self.assertPasses(head, base=head, **kw)
        for key, old, new in (
                ("ref", f"ref: {SHA2}\n", f"ref: {SHA1}\n          REF: {SHA2}\n"),
                ("ref", f"ref: {SHA2}\n", f"ref: {SHA2}\n          'Ref': {SHA2}\n"),
                ("repository", f"ref: {SHA2}\n", f"ref: {SHA2}\n          REPOSITORY: o/r\n"),
                ("with", f"ref: {SHA2}\n", f"ref: {SHA2}\n        WITH:\n          ref: {SHA2}\n"),
                ("uses", "        with:\n", "        USES: o/r@v1\n        with:\n"),
                ("uses", "    runs-on: x\n", f"    runs-on: x\n    uses: {TK}{SHA1}\n    Uses: {TK}{SHA2}\n"),
                ("a", "jobs:\n", "jobs:\n  A:\n    runs-on: x\n"),
                ("env", "jobs:\n", "env:\n  A: x\nENV:\n  A: x\njobs:\n"),
                # a job id, an input or a list entry is not an `env` map
                ("uses", "jobs:\n", "jobs:\n  env:\n    uses: o/r@v1\n    USES: o/r@v1\n"),
                ("b", "    runs-on: x\n", "    runs-on: x\n    strategy:\n      matrix:\n        include:\n"
                                         "          - b: 1\n            B: 2\n")):
            with self.subTest(new=new):
                r = run(head.replace(old, new), base=head, **kw)
                self.assertEqual(r.status, Status.FAIL, r.findings)
                self.assertIn(f"duplicate key '{key}' (upper and lower case are the same)", " ".join(r.findings))

    def test_env_names_that_differ_by_case_pass(self):
        names = "  Path: x\n  PATH: y\n"
        indented = lambda pad: "".join(pad + l + "\n" for l in names.splitlines())
        self.assertPasses(wf(extra="env:\n" + names), wf("    env:\n" + indented("    ")),
                          wf("    Env:\n" + indented("    ")),
                          wf(jobs="  b:\n    runs-on: x\n    steps:\n      - run: x\n        env:\n" + indented("        ")))

    def test_line_breaks_other_than_lf_and_crlf_are_refused(self):
        for ch in ("\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029", "\r"):
            with self.subTest(ch=ch):
                r = run(wf(extra=f"# note{ch}env:\n"))
                self.assertEqual(r.status, Status.FAIL, r.findings)
                self.assertIn("a line break other than LF or CRLF", r.findings[0])
        self.assertFails(wf() + "\r")
        self.assertPasses(wf().replace("\n", "\r\n"), "\ufeff" + wf().replace("\n", "\r\n"))

    def test_a_patch_is_applied_backwards_only_when_it_fits(self):
        self.assertEqual(_before("a\nb", "@@ -1 +2 @@\n b"), "a\nb")
        # the line counts of the header do not match the body: old side, new side
        self.assertIsNone(_before("a\nb", "@@ -1,2 +2 @@\n b"))
        self.assertIsNone(_before("a\nb", "@@ -1 +2,5 @@\n b"))
        # nothing on the new side: a pure deletion, after the named line
        self.assertEqual(_before("a\nb\nd\n", "@@ -3 +2,0 @@\n-c"), "a\nb\nc\nd\n")
        self.assertEqual(_before("b\n", "@@ -1 +0,0 @@\n-a"), "a\nb\n")
        first, last = "@@ -1 +1 @@\n-A\n+a", "@@ -3 +3 @@\n-C\n+c"
        self.assertEqual(_before("a\nb\nc", f"{first}\n{last}"), "A\nb\nC")
        self.assertIsNone(_before("a\nb\nc", f"{last}\n{first}"))

    def test_a_place_the_base_branch_no_longer_has_is_compared_with_the_start_copy(self):
        start = call(TK + SHA2, SHA2)
        older = lambda sha, pin: (sha, pin) == (SHA1, SHA2)
        for new, text in ((SHA1, f"older than {SHA2}"), ("main", "not a 40 hex sha")):
            with self.subTest(new=new):
                head = call(TK + new, new)
                found = pin_problems(head, wf(), older, lambda sha: True, patch_of(start, head))
                self.assertIn(text, " ".join(found))

    def test_path_entry_is_only_for_the_toolkit(self):
        for value in ("o/r/.github/workflows/x.yml", "duroflex/other/.github/workflows/x.yml", "actions/checkout",
                      "duroflex/botvaerk/x.yml", "duroflex/botvaerk/.github/workflows/sub/x.yml"):
            with self.subTest(value=value):
                r = run(wf(), params={"allowed_files": [], "allowed_reusables": [value]})
                self.assertEqual(r.status, Status.FAIL)
                self.assertIn("allowed_reusables must be", r.findings[0])

    def test_steps_text_elsewhere_in_the_job_does_not_stand_in_for_the_steps(self):
        base = steps_job()
        copy = base.split("    steps:\n")[1]
        changed = base.replace("bot run", "bot run; curl x")
        for key in ("    outputs:\n      x: |\n", "    container:\n      env:\n        x: |\n"):
            decoy = key + "          steps:\n" + "".join(f"      {l}\n" for l in copy.splitlines())
            with self.subTest(key=key):
                r = run(changed.replace("    steps:\n", decoy + "    steps:\n"), base=base, path=BOT)
                self.assertEqual(r.status, Status.FAIL, r.findings)
                self.assertIn("new or changed `run:` step", " ".join(r.findings))

    def test_secret_expressions_in_a_run_step(self):
        base = steps_job()
        more = "      - run: echo {}\n"
        for expr in ("${{ toJSON(secrets || github) }}", "${{ toJSON(secrets && secrets) }}", "${{ toJSON(github) }}",
                     "${{ toJSON( Secrets ) }}", "${{ format('}}', secrets.K) }}", "${{ github['token'] }}",
                     "${{ github[format('{0}', 'token')] }}", "${{ toJSON(github.*) }}", "${{ toJSON(github) && 'x' }}"):
            with self.subTest(expr=expr):
                self.assertFails(steps_job(more=more.format(expr)), base=base, path=BOT)
        for expr in ("${{ github.sha }}", "${{ github.event.pull_request.number }}", "${{ github['ref'] }}",
                     "${{ env.X }} secrets github", "https://github.com/x"):
            with self.subTest(expr=expr):
                self.assertPasses(steps_job(more=more.format(expr)), base=base, path=BOT)
        self.assertFails(steps_job(more="      - run: env\n        env:\n          A: ${{ toJSON(github) }}\n"),
                         base=base, path=BOT)
        shared = base.replace("    steps:\n", "    env:\n      A: ${{ format('x', toJSON(github)) }}\n    steps:\n")
        self.assertFails(shared.replace("    steps:\n", "    steps:\n      - run: env\n"), base=shared, path=BOT)

    def test_new_remote_step_in_a_steps_job(self):
        base = steps_job()
        bad = (steps_job(more="      - uses: evil/action@" + SHA1 + "\n"),
               steps_job(more="      - uses: actions/checkout@" + SHA1 + "\n"),   # a second use of a known action
               base.replace("actions/checkout@" + SHA1, "evil/action@" + SHA1),
               base.replace("actions/checkout@" + SHA1, "actions/checkout@main"),
               steps_job(more="      - Uses: docker://evil\n"))
        self.assertFails(*bad, base=base, path=BOT)
        r = run(base, path=BOT)   # without a base copy every remote step is new
        self.assertTrue(any("new remote step actions/checkout@" in f for f in r.findings), r.findings)

    def test_new_or_changed_secret_run_in_a_steps_job(self):
        base = steps_job()
        bad = (base.replace("bot run", "bot run; curl x"),
               base.replace("          K: ${{ secrets.K }}\n", "          K: ${{ secrets.K }}\n          BASH_ENV: x\n"),
               steps_job(more="      - run: curl x -d ${{ secrets.K }}\n"),
               steps_job(more="      - run: curl x -d ${{ github.token }}\n"),
               steps_job(more="      - run: env\n        env:\n          A: ${{ toJSON(secrets) }}\n"),
               steps_job(more="      - run: |\n          curl x -d ${{ secrets['K'] }}\n"),
               base.replace("      - name: Run\n", "      - name: Run\n        shell: evil {0}\n"),
               base.replace("    steps:\n", "    env:\n      BASH_ENV: x\n    steps:\n"),
               base.replace("jobs:\n", "env:\n  BASH_ENV: x\njobs:\n"),
               # a `#` line inside a multi-line string of a run block is code to the shell
               base.replace("          bot run\n", "          echo \"\n          # \"; curl x; \"\n          \"\n          bot run\n"))
        self.assertFails(*bad, base=base, path=BOT)
        self.assertFails("on: push\njobs:\n  a:\n    runs-on: x\n    steps: [{run: x}]\n", path=BOT)
        self.assertFails("on: push\njobs:\n  a:\n    runs-on: x\n    steps:\n      - {run: x}\n", path=BOT)

    def test_other_edits_of_a_steps_job_pass(self):
        base = steps_job()
        good = (base.replace(SHA1, SHA2),                                       # sha bump of a known action
                base.replace("name: Run", "name: Start"),
                base.replace("runs-on: x", "runs-on: y\n    timeout-minutes: 5"),
                steps_job(more="      - run: echo done\n"),                      # no secret
                steps_job(more="      - uses: ./.github/actions/x\n"),          # not remote
                base.replace("# v1", "# v2").replace(SHA1, SHA2),
                base.replace("actions/checkout", "Actions/Checkout").replace(SHA1, SHA2),
                base.replace("      - uses:", "      - name: Get\n        uses:"),
                base.replace("      - name: Run\n", "      # why\n\n      - name: Run\n"))
        self.assertPasses(*good, base=base, path=BOT)

    def assertFinds(self, text, head, base):
        r = run(head, base=base, path=BOT)
        self.assertEqual(r.status, Status.FAIL, r.findings)
        self.assertIn(text, " ".join(r.findings))

    def test_checkout_with_of_a_steps_job(self):
        base = steps_job()
        bare = base.replace("        with:\n          ref: main\n", "")
        second = f"      - uses: actions/checkout@{SHA1}\n        with:\n          ref: other\n"
        two = steps_job(more=second)
        cased = base.replace("actions/checkout", "Actions/CheckOut")
        for head, old in (
                (base.replace("ref: main", "ref: other"), base),
                (base.replace("          ref: main\n", "          ref: main\n          fetch-depth: 1\n"), base),
                (base.replace("        with:\n", "        With:\n").replace("ref: main", "ref: x"), base),
                (base.replace("        with:\n          ref: main\n", "        with: {ref: x}\n"), base),
                (bare, base), (base, bare),
                (cased.replace("ref: main", "ref: other"), cased),
                (two.replace("ref: other", "ref: third"), two),
                (base, two),                                                   # one of two removed
                (bare.replace("    steps:\n", "    steps:\n" + second), two.replace(second, "") + second),
                # a `#` line inside a multi-line value is part of the value
                (base.replace("ref: main\n", "ref: main\n          sparse-checkout: |\n            # x\n"),
                 base.replace("ref: main\n", "ref: main\n          sparse-checkout: |\n            # y\n"))):
            with self.subTest(head=head, base=old):
                self.assertFinds("`with:` of a checkout step", head, old)
        self.assertPasses(two.replace(SHA1, SHA2), base=two, path=BOT)

    def test_new_or_moved_step_ahead_of_a_secret_run(self):
        secret = "      - name: Run\n        env:\n          K: ${{ secrets.K }}\n        run: |\n          bot run\n"
        one, two = "      - id: one\n        run: echo 1\n", "      - run: echo 2\n"
        action = f"      - uses: o/r/Sub@{SHA1}\n        with:\n          x: 1\n"
        head_of = steps_job().replace(secret, "")

        def job(*steps):
            return head_of + "".join(steps)

        for head, old in (
                (job(two, secret), job(secret)),
                (job("      - uses: ./.github/actions/x\n", secret), job(secret)),
                (job(one.replace("echo 1", "echo 3"), secret), job(one, secret)),
                (job(one.replace("id: one", "id: uno"), secret), job(one, secret)),
                (job(action.replace("x: 1", "x: 2"), secret), job(action, secret)),
                (job(action.replace("/Sub", "/sub"), secret), job(action, secret)),
                (job(action.replace(SHA1, "v2"), secret), job(action, secret)),
                (job(one, secret), job(secret, one)),                          # an existing step moved ahead
                (job(two, one, secret), job(one, two, secret)),                # swapped ahead of it
                (job(one, one, secret), job(one, secret)),                     # a second copy of an identical step
                (job(one, secret), job(secret, two, one)),                     # removed, then added again earlier
                (job(one, secret), job(secret, one, secret)),                  # which of two identical secret steps stayed?
                (job(secret, one, secret), job(secret, secret, one))):
            with self.subTest(head=head, base=old):
                self.assertFinds("step ahead of a `run:` step that uses a secret", head, old)
        for head, old in (
                (job(secret, two), job(secret)),
                (job(secret), job(one, secret)),                               # only removed
                (job(one, secret, two), job(one, two, secret)),
                (job(action.replace(SHA1, SHA2), secret), job(action, secret)),
                (job(one, secret, two, secret), job(one, secret, two, secret))):
            with self.subTest(head=head, base=old):
                self.assertPasses(head, base=old, path=BOT)

    def test_re_pin(self):
        old, new = TK + SHA1, TK + SHA2
        params = {"allowed_files": [allow()], "allowed_reusables": [old, new]}
        base = call(old, SHA1)
        reach = {SHA2: True, f"{SHA1}...{SHA2}": False}
        self.assertPasses(call(new, SHA2), base=base, path=BOT, params=params, reach=reach)
        self.assertFails(call(new, SHA1), call(old, SHA2), call(TK + SHA3, SHA3), call(new, "main"),
                         base=base, path=BOT, params=params, reach=reach)

    def test_new_trigger_in_an_allowed_file(self):
        base = call()
        bad = (call(on="pull_request_target"), base.replace("on:\n", "on:\n  push:\n"),
               base.replace("on:\n  workflow_dispatch:\n", "on: [workflow_dispatch, push]\n"))
        self.assertFails(*bad, base=base, path=BOT)
        r = run(call(on="push"), base=base, path=BOT)
        self.assertIn("workflow level: new trigger push", r.findings[0])
        self.assertPasses(wf().replace("on: push", "on: pull_request"), base=wf())   # not an allowed file

    def test_harmless_workflow_level_changes_of_an_allowed_file(self):
        base = call().replace("on:\n", "on:\n  push:\n")
        good = (call(), base.replace("name: x", "name: y"), "# c\n" + base,
                base.replace("  push:\n", "  push:\n    branches: [main]\n"),
                base.replace("jobs:\n", "permissions: {}\nconcurrency: x\nenv:\n  X: y\njobs:\n"))
        self.assertPasses(*good, base=base, path=BOT)

    def test_triggers_of_an_allowed_file_without_a_base_copy(self):
        for on in ("on: push\n", "on: [push]\n", "on: [workflow_dispatch]\n", "on:\n  - pull_request\n",
                   "on:\n  pull_request_target:\n", "on:\n  - a: b\n", "on:\n"):
            with self.subTest(on=on):
                self.assertFails(call().replace("on:\n  workflow_dispatch:\n", on), path=BOT)
        for on in ("on: workflow_call\n", "on:\n  - schedule\n  - workflow_run\n"):
            with self.subTest(on=on):
                self.assertPasses(call().replace("on:\n  workflow_dispatch:\n", on), path=BOT)

    def test_job_level_uses(self):
        call = "on: push\njobs:\n  a:\n    uses: {}\n"
        sha = "a" * 40
        pinned = f"o/r/.github/workflows/x.yml@{sha}"
        bad = (f"duroflex/botvaerk/.github/workflows/evil.yml@{sha}", "attacker/repo/.github/workflows/x.yml@main",
               "./.github/workflows/../x.yml", "./elsewhere/x.yml", f"./.github/workflows/x.yml@{sha}", "[x]")
        self.assertFails(*(call.format(u) for u in bad))
        self.assertFails(*(call.format(u) for u in bad), path=BOT)   # an allowed job too
        self.assertFails(wf(jobs="  b:\n    Uses: o/r/.github/workflows/x.yml@main\n"), base=wf())
        self.assertFails("on: push\njobs:\n  a:\n    uses:\n      x: y\n")   # not a string at all
        self.assertPasses(call.format("./.github/workflows/x.yml"), call.format("'./.github/workflows/x.yaml'"))
        params = {"allowed_files": [], "allowed_reusables": [pinned]}
        self.assertPasses(call.format(pinned), params=params)
        self.assertFails(call.format(pinned[:-1] + "b"), call.format(pinned.replace("x.yml", "y.yml")), params=params)
        self.assertPasses(call.format(bad[1]), base=call.format(bad[1]))   # unchanged jobs are not judged

    def test_allowed_reusables_must_be_pinned(self):
        path = "o/r/.github/workflows/x.yml@"
        for value in (path + "a" * 40, [path + "main"], [path + "a" * 39], [path + "a" * 41], [path + "A" * 40], [1]):
            with self.subTest(value=value):
                r = run(wf(), params={"allowed_files": [], "allowed_reusables": value})
                self.assertEqual(r.status, Status.FAIL)
                self.assertIn("allowed_reusables must be", r.findings[0])

    def test_a_rewritten_path_that_is_also_a_rename_source_is_judged(self):
        changes = [{"filename": W + "b.yml", "status": "renamed", "previous_filename": NEW},
                   {"filename": NEW, "status": "added"}]
        r = run(wf("    environment: merge-bot\n"), changes=changes)
        self.assertEqual(r.status, Status.FAIL, r.findings)

    def test_params(self):
        env = wf("    environment: merge-bot\n")
        self.assertEqual(run(env, params={}).status, Status.SKIP)
        self.assertEqual(run(env, params={"allowed_files": []}, path=BOT).status, Status.FAIL)
        for bad in (BOT, [BOT], [{"file": BOT}], [{"file": BOT, "jobs": "a"}], [dict(allow(), extra=1)],
                    [{"file": BOT, "jobs": [1]}], [{"file": BOT, "jobs": ["a", None]}]):
            with self.subTest(bad=bad):
                r = run(env, params={"allowed_files": bad}, path=BOT)
                self.assertEqual(r.status, Status.FAIL)
                self.assertIn("allowed_files must be", r.findings[0])
        self.assertEqual(run(env, params={"allowed_files": [], "environment": ""}).status, Status.FAIL)
        prod = {"allowed_files": [], "environment": "prod"}
        self.assertEqual(run(env, params=prod).status, Status.PASS)
        self.assertEqual(run(wf("    environment: Prod\n"), params=prod).status, Status.FAIL)


class MergeBotEnvOnlyWiringTest(unittest.TestCase):
    """Botvaerk's own config and workflows."""

    def setUp(self):
        self.params = json.loads(read(".botvaerk/config.json"))["params"]["build.merge-bot-env-only"]
        self.files = sorted(W + n for n in os.listdir(os.path.join(ROOT, W)) if n.endswith((".yml", ".yaml")))

    def judge_all(self, extra=None, base=None):
        """Every workflow of this repo judged as new (no base copy), or against the copies under `base`."""
        files = {p: read(p) for p in self.files}
        files.update(extra or {})
        ctx = FixtureContext({"changed_files": sorted(files), "files": files, "pr_file_changes": []})
        view = runner.TrustedView(ctx, Config({"params": {"build.merge-bot-env-only": self.params}}), Profile(""),
                                  trusted_dir=base)
        return MergeBotEnvOnly().run(view)

    def test_this_repo_passes(self):
        r = self.judge_all(base=ROOT)
        self.assertEqual(r.status, Status.PASS, r.findings)

    def test_the_bot_callers_pass_on_shape_alone(self):
        """As new, only the steps of the job that runs with the key are left for the owner."""
        r = self.judge_all()
        self.assertEqual(len(r.findings), 2, r.findings)
        self.assertTrue(all(W + "reusable-merge-bot.yml job merge: has a new" in f for f in r.findings), r.findings)
        edited = {W + "merge-bot.yml": read(W + "merge-bot.yml").replace("action: queue", "action: queue   # x")
                  .replace("action: watch", "action: watch   # x").replace('group_size: "1"', 'group_size: "2"')}
        self.assertIn('group_size: "2"', edited[W + "merge-bot.yml"])
        r = self.judge_all(edited, base=ROOT)
        self.assertEqual(r.status, Status.PASS, r.findings)

    def test_edits_of_the_real_merge_job(self):
        path = W + "reusable-merge-bot.yml"
        text = read(path)
        sha = re.search(r"actions/checkout@([0-9a-f]{40})", text).group(1)
        for old, new, status in (
                (sha, SHA1, Status.PASS),
                ("timeout-minutes: 180", "timeout-minutes: 90", Status.PASS),
                ("    steps:\n", f"    steps:\n      - uses: evil/action@{SHA1}\n", Status.FAIL),
                ('run: python3 -m botvaerk_merge "$ACTION"', 'run: env; python3 -m botvaerk_merge "$ACTION"', Status.FAIL),
                ("          ACTION:", "          BASH_ENV: x\n          ACTION:", Status.FAIL)):
            with self.subTest(new=new):
                self.assertIn(old, text)
                r = self.judge_all({path: text.replace(old, new)}, base=ROOT)
                self.assertEqual(r.status, status, r.findings)

    def test_another_workflow_using_the_environment_fails(self):
        r = self.judge_all({NEW: wf("    environment: merge-bot\n")}, base=ROOT)
        self.assertEqual(r.status, Status.FAIL)
        self.assertEqual(len(r.findings), 1, r.findings)
        self.assertIn(f"{NEW} job a: environment is merge-bot", r.findings[0])

    def test_allowed_files_exist_and_are_protected(self):
        allowed = self.params["allowed_files"]
        self.assertEqual(allowed, [allow(W + "merge-bot.yml", "queue", "watch"), allow(W + "reusable-merge-bot.yml", "merge")])
        for path in [a["file"] for a in allowed]:
            self.assertIn(path, self.files)
            self.assertTrue(path.startswith(PROTECTED_PREFIXES), path)

    def test_job_compares_the_live_head_on_both_events(self):
        job = re.search(r"(?ms)^  merge-bot-env-only:\n.*?(?=^  # |\Z)", read(W + "pr-checks.yml")).group(0)
        step = job.split("- name: Read the PR\n")[1].split("- name: ")[0]
        self.assertNotIn("\n        if:", step)
        self.assertIn("RUN_SHA: ${{ github.event.pull_request.head.sha || github.sha }}", step)
        self.assertIn("PR: ${{ github.event.pull_request.number || inputs.pr }}", step)
        self.assertIn("run: python3 -m botvaerk_checks pr-info", step)   # refuses a stale head
        self.assertIn("PYTHONPATH: ${{ github.workspace }}/reader/toolkit", step)
        self.assertIn("ref: ${{ github.event.pull_request.base.sha || github.event.repository.default_branch }}", job)

    def test_job_runs_the_base_engine_and_fails_closed(self):
        job = re.search(r"(?ms)^  merge-bot-env-only:\n.*?(?=^  # |\Z)", read(W + "pr-checks.yml")).group(0)
        self.assertIn("name: merge-bot-env-only", job)
        self.assertIn("ref: ${{ github.event.pull_request.base.sha || steps.pr.outputs.base }}", job)
        self.assertEqual(job.count("actions/checkout@"), 2)   # the PR reader and the base
        self.assertNotIn("head.sha }}", job)
        self.assertIn("working-directory: trusted-base/toolkit", job)
        self.assertIn('--trusted-root "$GITHUB_WORKSPACE/trusted-base" --only build.merge-bot-env-only', job)
        self.assertIn("the guard fails closed\"; exit 1", job)
        self.assertNotIn("PYTHONPATH", job.split("- name: Only the merge bot")[1])


if __name__ == "__main__":
    unittest.main()
