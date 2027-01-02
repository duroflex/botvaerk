"""One source for protected paths (#152): the matcher, the bot's trusted read, the checks' defaults and the doctor row."""
import json
import unittest
from unittest import mock

import botvaerk_merge_bot as bot
import botvaerk_refresh_prs as refresh
from botvaerk_checks import doctor
from botvaerk_checks.api import Status
from botvaerk_checks.checks import build_base_allowed as base_allowed
from botvaerk_checks.checks.build_protected_path_pure import DEFAULT, ProtectedPathPure
from botvaerk_checks.checks.build_ready_means_ready import ReadyMeansReady, is_trivial
from botvaerk_checks.checks.validate_qa_tier import ValidateQaTier
from botvaerk_checks.config import Config, ConfigError
from botvaerk_checks.lib import protected
from botvaerk_checks.lib.codeowners import LOCATIONS
from botvaerk_checks.lib.qa_tier import tier
from botvaerk_checks.root import MemoryRoot, SplitRoot
from botvaerk_forge import ForgeError, GitHubForge
from tests.test_doctor import manifest
from tests.test_merge_bot import CFG, Fake, decide, fail_read, make_pr, REPO

PATH = ".botvaerk/config.json"


def text(*entries, **more):
    return json.dumps(dict(more, protected_paths=list(entries)))


def forge(file, texts, base="batch/x"):
    f = Fake(files=[{"filename": file}], pr=make_pr(base={"ref": base, "repo": {"full_name": REPO}}))
    f.texts.update({(PATH, ref): t for ref, t in texts.items()})
    return f


class Ctx:
    def __init__(self, files, config):
        self.changed_files, self.config = files, config
        self.pr = {"head_ref": "claude/x", "base_ref": "main"}


class Matcher(unittest.TestCase):
    def test_prefix_or_glob(self):
        for path, entry in (("scripts/check_a.py", "scripts/check_"), ("a.py.bak", "a.py"), ("deploy/x/y.yaml", "deploy/*.yaml"),
                            ("ops/a", "ops/"), ("odd[1]/a", "odd[1]/")):
            self.assertTrue(protected.matches(path, entry), (path, entry))
        self.assertFalse(protected.matches("src/a.py", "ops/"))

    def test_builtins_are_the_bots(self):
        self.assertEqual({g.rstrip("*") for g in protected.BUILTIN_GLOBS}, set(bot.PROTECTED_PREFIXES))
        self.assertEqual(DEFAULT, list(protected.BUILTIN_GLOBS))
        for path in LOCATIONS:
            self.assertTrue(protected.is_protected(path), path)

    def test_malformed(self):
        for value in ("ops/", [1], [""], ["/"], {}, ["a", None]):
            with self.assertRaises(ValueError, msg=value):
                protected.parse(value)
            with self.assertRaises(ConfigError):
                Config({"protected_paths": value})
        for bad in ("{", "[]", '{"protected_paths": ["a"], "protected_paths": []}'):
            with self.assertRaises(ValueError, msg=bad):
                protected.from_config_text(bad)
        self.assertEqual(protected.from_config_text(None), ())
        self.assertEqual(protected.from_config_text("{}"), ())
        self.assertEqual(Config({}).protected_paths, ())
        self.assertEqual(Config({"protected_paths": ["/a/"]}).protected_paths, ("a/",))
        self.assertEqual(Config({"protected_paths": ["a"]}).unknown_keys, [])

    def test_entry_that_can_protect_nothing(self):
        for entry in ("./ops/", "/./ops/", "ops/./a", "../ops/", "ops/../a", "ops//a", "ops//"):
            with self.assertRaisesRegex(ValueError, "protect nothing", msg=entry):
                protected.parse([entry])
            with self.assertRaises(ConfigError, msg=entry):
                Config({"protected_paths": [entry]})
        live = [".github/", ".env", "ops/.", "ops/..", "a..b/", "deploy/.*"]
        self.assertEqual(protected.parse(live), tuple(live))

    def test_null_is_not_an_empty_list(self):
        for read in (lambda: protected.parse(None), lambda: protected.from_config_text('{"protected_paths": null}')):
            with self.assertRaisesRegex(ValueError, "must be a list"):
                read()
        with self.assertRaises(ConfigError):
            Config({"protected_paths": None})

    def test_covered(self):
        self.assertTrue(protected.covered("scripts/a.py", ["scripts/a.py"]))
        self.assertTrue(protected.covered("scripts/check_", ["scripts/*"]))
        self.assertTrue(protected.covered("ops/x/*", ["ops/*"]))
        for entry, glob in (("scripts/check_", "scripts/check_"), ("ops/", "ops/"), ("ops", "ops/*"), ("a/", "b/*")):
            self.assertFalse(protected.covered(entry, [glob]), (entry, glob))


class Bot(unittest.TestCase):
    def test_config_on_main_protects_and_the_head_is_never_read(self):
        f = forge("ops/a.py", {"main": text("ops/")})
        self.assertEqual(decide(f)[0], "refuse")
        refs = {r[2] for r in f.reads if r[0] == "file_text"}
        self.assertEqual(refs, {"main", "batch/x"})

    def test_a_head_copy_changes_nothing(self):
        f = forge("ops/a.py", {"abc": text("ops/"), "feat": text("ops/")})
        self.assertEqual(decide(f), ("merge", []))

    def test_base_branch_adds_but_cannot_drop(self):
        self.assertEqual(decide(forge("ops/a", {"batch/x": text("ops/")}))[0], "refuse")
        self.assertEqual(decide(forge("ops/a", {"main": text("ops/"), "batch/x": text()}))[0], "refuse")

    def test_trunk_reads_once(self):
        f = forge("ops/a", {"main": text("ops/")}, base="main")
        d, r = bot.evaluate(f, f.pr, dict(CFG, target_branches=["main"], allow_trunk=True))
        self.assertEqual(d, "refuse")
        self.assertIn("`ops/a`", r[0])
        self.assertEqual(len([x for x in f.reads if x[0] == "file_text"]), 1)

    def test_renamed_away_and_input_union(self):
        f = forge("src/a", {"main": text("ops/")})
        f.files[7] = [{"filename": "src/a", "previous_filename": "ops/a"}]
        self.assertEqual(decide(f)[0], "refuse")
        cfg = dict(CFG, protected_paths=["extra/"])
        for file in ("extra/a", "ops/a", "toolkit/a"):
            self.assertEqual(decide(forge(file, {"main": text("ops/")}), cfg)[0], "refuse", file)

    def test_nothing_set_is_unchanged(self):
        for texts in ({}, {"main": "{}"}):
            self.assertEqual(decide(forge("src/a", texts))[0], "merge")

    def test_fail_closed(self):
        for bad in ("{", text(""), '{"protected_paths": "ops/"}'):
            with self.assertRaises(ValueError, msg=bad):
                decide(forge("src/a", {"main": bad}))
        f = forge("src/a", {})
        fail_read(f, "file_text", ForgeError(500, "down"))
        with self.assertRaises(ForgeError):
            decide(f)
        f = forge("src/a", {"main": "{"})
        with mock.patch.object(bot, "event_prs", lambda forge_, event: [f.pr]):
            rows = bot.run(f, {}, CFG, False)
        self.assertEqual([r["decision"] for r in rows], ["error"])
        self.assertEqual(f.writes, [])

    def test_ref_is_quoted(self):
        seen = []

        class Api:
            repo = REPO

            def get(self, path):
                seen.append(path)
                return {"content": ""}
        GitHubForge(api=Api()).file_text(PATH, "claude/a&b#c")
        self.assertTrue(seen[0].endswith("?ref=claude/a%26b%23c"), seen)


class Refresh(unittest.TestCase):
    def guard(self, file, inputs=()):
        f = forge(file, {"main": text("ops/")})
        f.files[7] = [{"filename": file, "additions": 1, "deletions": 0}]
        f.comments[7] = [{"body": "QA: self-check (trivial)"}]
        return refresh.guard_one(f, f.pr, {"qa_gates": ["validate→deliver"], "protected_paths": list(inputs),
                                           "sleep": lambda s: None})[0]

    def test_protected_is_never_trivial(self):
        self.assertEqual(self.guard("src/a"), "ok")
        self.assertEqual(self.guard("ops/a"), "drafted")
        self.assertEqual(self.guard("toolkit/a", ["extra/"]), "drafted")   # the input adds, never replaces
        self.assertEqual(self.guard("extra/a", ["extra/"]), "drafted")


class Checks(unittest.TestCase):
    cfg = Config({"protected_paths": ["ops/"]})

    def test_pure_uses_list_unless_overridden(self):
        check = ProtectedPathPure()
        self.assertEqual(check.run(Ctx(["ops/a", "src/a"], self.cfg)).status, Status.WARN)
        over = Config({"protected_paths": ["ops/"], "params": {"build.protected-path-pure": {"protected_paths": ["ci/*"]}}})
        self.assertEqual(check.run(Ctx(["ops/a", "src/a"], over)).status, Status.PASS)

    def test_base_paths_marker(self):
        params = {"allowed_bases": [{"head": "claude/*", "bases": ["main"], "base_paths": {"main": "protected_paths"}}]}
        for files, want in ((["ops/a"], Status.PASS), (["toolkit/a"], Status.PASS), (["src/a"], Status.FAIL)):
            got = base_allowed.evaluate("x", Ctx(files, self.cfg), params, "main", self.cfg.protected_paths)
            self.assertEqual(got.status, want, files)

    def test_ready_means_ready_self_check(self):
        def run(path, config):
            ctx = Ctx([path], config)
            ctx.pr = {"draft": False, "mergeable": True, "additions": 1, "deletions": 0}
            ctx.comments = [{"body": "QA: self-check (trivial)"}]
            return ReadyMeansReady().run(ctx).status
        gates = {"params": {"build.ready-means-ready": {"qa_gates": ["validate→deliver"]}}}
        config = Config(dict(gates, protected_paths=["ops/"]))
        self.assertEqual(run("src/a", config), Status.PASS)
        self.assertEqual(run("ops/a", config), Status.FAIL)
        self.assertEqual(run("ops/a", Config(gates)), Status.PASS)

    def test_qa_tier_check_gets_the_list(self):
        def run(config):
            ctx = Ctx(["ops/a"], config)
            ctx.pr, ctx.issue, ctx.comments = {"additions": 1, "deletions": 0}, {}, []
            return ValidateQaTier().run(ctx).evidence
        self.assertIn("tier=deep;", run(self.cfg))
        self.assertIn("tier=trivial;", run(Config()))

    def test_trivial_and_tier(self):
        self.assertTrue(is_trivial(["ops/a"], 1))
        self.assertFalse(is_trivial(["ops/a"], 1, entries=("ops/",)))
        self.assertEqual(tier(["ops/a"], 1), "trivial")
        self.assertEqual(tier(["ops/a"], 1, entries=("ops/",)), "deep")
        self.assertEqual(tier(["ops/a"], 1, {"risky_globs": ["x"]}, ("ops/",)), "light")


class Doctor(unittest.TestCase):
    WF = ".github/workflows/bot.yml"

    def row(self, config, inputs=None):
        files = {}
        if inputs:
            files[self.WF] = "jobs:\n  q:\n    with:\n      protected_paths: |\n" + "".join(
                f"        {e}\n" for e in inputs) + "      base: main\n"
        head = MemoryRoot(files)
        head.files[PATH] = json.dumps(config)   # set after: MemoryRoot would refuse a malformed config itself
        return doctor.check_protected_paths(SplitRoot(MemoryRoot(), head))

    def lists(self, globs, listed=None):
        out = {"params": {"build.base-allowed": {"allowed_bases": [
            {"head": "claude/*", "bases": ["main"], "base_paths": {"main": globs}}]}}}
        return dict(out, protected_paths=listed) if listed else out

    def test_silent_when_nothing_is_set(self):
        self.assertIsNone(self.row(self.lists(["ci/*"])))

    def test_override_missing_a_listed_path_fails(self):
        row = self.row(self.lists(list(DEFAULT), ["ops/"]))
        self.assertEqual(row.status, Status.FAIL)
        self.assertIn("ops/", row.findings[0])
        self.assertEqual(self.row(self.lists(DEFAULT + ["ops/*"], ["ops/"])).status, Status.PASS)
        for check in ("build.protected-path-pure", "build.ready-means-ready"):
            config = {"protected_paths": ["ops/"], "params": {check: {"protected_paths": list(DEFAULT)}}}
            self.assertEqual(self.row(config).status, Status.FAIL, check)

    def test_missing_builtin_or_input_warns(self):
        self.assertEqual(self.row(self.lists(["ops/*"], ["ops/"])).status, Status.WARN)
        row = self.row(self.lists(list(DEFAULT)), ["scripts/a.py"])
        self.assertEqual(row.status, Status.WARN)
        self.assertIn("scripts/a.py", row.findings[0])

    def test_input_covered_by_lists_still_says_deprecated(self):
        row = self.row(self.lists(DEFAULT + ["scripts/a.py"]), ["scripts/a.py"])
        self.assertEqual((row.status, len(row.findings)), (Status.WARN, 1))
        self.assertEqual(self.row({"protected_paths": ["scripts/a.py"]}, ["scripts/a.py"]).status, Status.PASS)

    def test_diagnose_has_the_row(self):
        head = MemoryRoot()
        head.files[PATH] = text("./ops/")
        rows = doctor.diagnose(SplitRoot(MemoryRoot(), head), manifest())
        row = next(r for r in rows if r.check_id == "doctor.protected-paths")
        self.assertEqual(row.status, Status.FAIL)
        self.assertIn("./ops/", row.findings[0])

    def test_malformed_proposed_config_fails(self):
        self.assertEqual(self.row({"protected_paths": "ops/"}).status, Status.FAIL)


if __name__ == "__main__":
    unittest.main()
