import contextlib
import datetime
import io
import json
import os
import tempfile
import unittest
import unittest.mock

import learning_ledger as ll

TODAY = datetime.date(2026, 12, 12)
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def lesson(id, words=10, **kw):
    return {"id": id, "role": "qa", "area": "ci", "status": "proposed", "usefulness": "0",
            "date": "2026-12-12", "occurrences": "1", "body": " ".join(["w"] * words), **kw}


def ids(lessons):
    return [l["id"] for l in lessons]


class Parse(unittest.TestCase):
    def test_front_matter_and_body(self):
        meta, body = ll.parse("---\nid: a\nfiles: x.py, y.py\n---\nProblem: p\n")
        self.assertEqual(meta, {"id": "a", "files": "x.py, y.py"})
        self.assertEqual(body, "Problem: p")

    def test_no_front_matter(self):
        self.assertEqual(ll.parse("just text"), ({}, "just text"))

    def test_seed_lessons_are_valid(self):
        lessons = ll.load(os.path.join(ROOT, "learning", "ledger"))
        self.assertGreaterEqual(len(lessons), 10)
        for l in lessons:
            self.assertEqual(l["status"], "proposed")
            self.assertTrue(l["body"])
            datetime.date.fromisoformat(l["date"])


class Select(unittest.TestCase):
    def pick(self, lessons, **kw):
        return ids(ll.select(lessons, "qa", "ci", today=TODAY, **kw))

    def test_ranks_by_usefulness_times_recency(self):
        old_useful = lesson("old", usefulness="3", date="2025-12-12")   # 4 x 2^-4 = 0.25
        fresh_plain = lesson("fresh", usefulness="0")                   # 1
        voted = lesson("voted", usefulness="2")                         # 3
        self.assertEqual(self.pick([old_useful, fresh_plain, voted]), ["voted", "fresh", "old"])

    def test_filters_tags_and_archived(self):
        lessons = [lesson("ok"), lesson("any", role="any", area="any"), lesson("other", role="dev", area="docs"),
                   lesson("gone", status="retired"), lesson("rev", status="reverted")]
        self.assertEqual(sorted(self.pick(lessons)), ["any", "ok"])

    def test_comma_list_tags_match_any_given_filter(self):
        lessons = [lesson("roles", role="dev, qa", area="docs"), lesson("areas", role="dev", area="ci,docs"),
                   lesson("none", role="dev", area="docs")]
        self.assertEqual(sorted(self.pick(lessons)), ["areas", "roles"])

    def test_files_and_failure_type_filters(self):
        lessons = [lesson("f", role="dev", area="docs", files="scripts/a.py, .github/workflows"),
                   lesson("t", role="dev", area="docs", failure_type="stale-state, wip"),
                   lesson("none", role="dev", area="docs")]
        got = ids(ll.select(lessons, "qa", "ci", files="scripts/a.py,.github/workflows/x.yml",
                            failure_type="wip", today=TODAY))
        self.assertEqual(sorted(got), ["f", "t"])

    def test_more_matching_tags_rank_higher(self):
        lessons = [lesson("one-hit", area="docs", usefulness="5"), lesson("two-hits", usefulness="0")]
        self.assertEqual(self.pick(lessons), ["two-hits", "one-hit"])

    def test_negative_usefulness_is_clamped_and_ties_go_to_newest(self):
        lessons = [lesson("old", usefulness="-5", date="2026-01-01"), lesson("new", usefulness="-2", date="2026-12-01"),
                   lesson("good", usefulness="0", date="2026-01-01")]
        self.assertEqual(self.pick(lessons), ["good", "new", "old"])

    def test_soft_budget_stops_after_overshoot(self):
        lessons = [lesson("a", 60, usefulness="2"), lesson("b", 60, usefulness="1"), lesson("c", 60)]
        self.assertEqual(self.pick(lessons, budget_words=100), ["a", "b"])  # b crosses 100, c is not loaded
        self.assertEqual(self.pick(lessons, budget_words=60), ["a"])

    def test_nothing_is_dropped_when_budget_is_large(self):
        self.assertEqual(len(self.pick([lesson(str(i)) for i in range(50)])), 50)


class Promote(unittest.TestCase):
    def test_two_occurrences_not_yet_promoted(self):
        lessons = [lesson("one", occurrences="1"), lesson("two", occurrences="2"),
                   lesson("done", occurrences="5", promoted="scripts/x.py"),
                   lesson("dead", occurrences="4", status="retired")]
        self.assertEqual(ids(ll.to_promote(lessons)), ["two"])

    def test_class_routing(self):
        check = lesson("slip", occurrences="2", **{"class": "check"}, body="What: bad flag")
        rule = lesson("approach", occurrences="2", **{"class": "lesson"})
        self.assertIn("lint/check issue", ll.promote_text(check))
        self.assertIn("Title: Add a check for slip", ll.promote_text(check))
        self.assertIn("playbook rule", ll.promote_text(rule))
        self.assertNotIn("lint/check", ll.promote_text(rule))


class Record(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.led = os.path.join(self.dir.name, "ledger")
        self.log = os.path.join(self.dir.name, "misses.jsonl")
        self.addCleanup(self.dir.cleanup)

    def rec(self, day=12, **kw):
        args = dict(id="bad-flag", role="dev", area="ci", trigger="ci-red", cls="check", what="w", why="y",
                    next_time="n", files="scripts/a.py")
        args.update(kw)
        return ll.record(self.led, self.log, today=datetime.date(2026, 12, day), **args)

    def rows(self):
        with open(self.log) as f:
            return [json.loads(l) for l in f]

    def test_new_record(self):
        self.assertFalse(self.rec())
        meta, body = ll.parse(open(os.path.join(self.led, "bad-flag.md")).read())
        self.assertEqual((meta["status"], meta["trigger"], meta["class"], meta["occurrences"], meta["files"]),
                         ("proposed", "ci-red", "check", "1", "scripts/a.py"))
        self.assertEqual(body, "What: w\nWhy: y\nNext time: n")
        self.assertEqual(self.rows(), [{"date": "2026-12-12", "id": "bad-flag", "trigger": "ci-red",
                                        "class": "check", "repeat": False}])

    def test_repeat_bumps_and_keeps_file(self):
        self.rec()
        self.assertTrue(self.rec(day=14, what="other"))
        meta, body = ll.parse(open(os.path.join(self.led, "bad-flag.md")).read())
        self.assertEqual((meta["occurrences"], meta["date"]), ("2", "2026-12-14"))
        self.assertTrue(body.startswith("What: w"))
        self.assertEqual([r["repeat"] for r in self.rows()], [False, True])
        self.assertEqual(ids(ll.to_promote(ll.load(self.led))), ["bad-flag"])

    def test_loaded_by_select(self):
        self.rec()
        got = ll.select(ll.load(self.led), "dev", "ci", today=datetime.date(2026, 12, 12))
        self.assertEqual(ids(got), ["bad-flag"])


class Metric(unittest.TestCase):
    def test_repeat_rate(self):
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "m.jsonl")
            self.assertEqual(ll.repeat_rate(log), (0, 0))
            self.assertEqual(ll.repeat_rate_line(log), "Repeat rate: no misses recorded.")
            rows = [("2026-12-01", False), ("2026-12-10", True), ("2026-12-11", False), ("2026-12-12", True)]
            with open(log, "w") as f:
                f.write("\n".join(json.dumps({"date": d_, "repeat": r}) for d_, r in rows) + "\n\n")
            self.assertEqual(ll.repeat_rate(log), (2, 4))
            self.assertEqual(ll.repeat_rate(log, "2026-12-10"), (2, 3))
            self.assertEqual(ll.repeat_rate_line(log), "Repeat rate: 50% (2 repeats of 4 recorded misses)")


REC = ["record", "--id", "x-1", "--role", "dev", "--area", "ci", "--trigger", "ci-red", "--class", "check",
       "--what", "w", "--why", "y", "--next", "run the linter before review"]


class Cli(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.led, self.log = os.path.join(tmp.name, "led"), os.path.join(tmp.name, "m.jsonl")
        p = unittest.mock.patch.dict(os.environ, {"LEARNING_LEDGER": self.led, "LEARNING_MISSES": self.log})
        p.start()
        self.addCleanup(p.stop)

    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = ll.main(list(argv))
        return code, out.getvalue()

    def test_record_new_then_repeat(self):
        self.assertEqual(self.run_main(*REC), (0, "x-1: recorded\n"))
        self.assertEqual(self.run_main(*REC), (0, "x-1: repeat, occurrences bumped\n"))
        self.assertTrue(os.path.exists(os.path.join(self.led, "x-1.md")))

    def test_repeat_rate(self):
        self.assertEqual(self.run_main("repeat-rate"), (0, "Repeat rate: no misses recorded.\n"))
        self.run_main(*REC)
        self.run_main(*REC)
        self.assertEqual(self.run_main("repeat-rate"), (0, "Repeat rate: 50% (1 repeats of 2 recorded misses)\n"))
        self.assertEqual(self.run_main("repeat-rate", "--since", "2999-01-01"), (0, "Repeat rate: no misses recorded.\n"))

    def test_select_and_promote(self):
        self.assertEqual(self.run_main("promote"), (0, ""))
        self.run_main(*REC)
        self.assertEqual(self.run_main("promote"), (0, ""))
        self.run_main(*REC)
        code, out = self.run_main("select", "--role", "dev", "--area", "ci")
        self.assertEqual(code, 0)
        self.assertIn("## x-1 (proposed, seen 2x)", out)
        self.assertEqual(self.run_main("select", "--role", "nobody", "--area", "none"), (0, ""))
        code, out = self.run_main("promote")
        self.assertEqual(code, 0)
        self.assertIn("x-1: seen 2x, file a lint/check issue", out)

    def test_rejects_bad_args(self):
        bad = [[], ["record"], [a for a in REC if a not in ("--what", "w")], ["select", "--role", "dev"]]
        bad.append([("bogus" if REC[i - 1] == "--trigger" else a) for i, a in enumerate(REC)])
        bad.append([("bogus" if REC[i - 1] == "--class" else a) for i, a in enumerate(REC)])
        for flag in ("--id", "--role", "--area", "--trigger", "--class", "--what", "--why", "--next"):
            i = REC.index(flag)
            bad.append(REC[:i] + REC[i + 2:])
        for flag in ("--role", "--area"):
            bad.append(["select"] + [a for a in ("--role", "dev", "--area", "ci") if a not in (flag, {"--role": "dev", "--area": "ci"}[flag])])
        for argv in bad:
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    ll.main(argv)
        self.assertFalse(os.path.exists(self.led))

    def err(self, argv):
        with contextlib.redirect_stderr(io.StringIO()) as e, self.assertRaises(SystemExit) as cm:
            ll.main(argv)
        self.assertEqual(cm.exception.code, 2)
        return e.getvalue()

    def with_flag(self, flag, value):
        i = REC.index(flag)
        return REC[:i + 1] + [value] + REC[i + 2:]

    def test_rejects_vague_next(self):
        for text in ("be careful", "Double-check", "pay attention!", "Be more careful.", "check again", "one two three",
                     "Be careful next time!", "be more careful next time", "double-check everything again",
                     "Pay more attention next time", "check again before asking", ""):
            with self.subTest(text=text):
                self.assertIn("--next is too vague", self.err(self.with_flag("--next", text)))
        self.assertFalse(os.path.exists(self.led))
        self.assertFalse(os.path.exists(self.log))
        self.assertEqual(self.run_main(*self.with_flag("--next", "run four concrete words"))[0], 0)

    def test_vague_boundary(self):
        self.assertTrue(ll.vague("a b c"))
        self.assertFalse(ll.vague("a b c d"))
        self.assertFalse(ll.vague("run it, then fix. again?"))
        self.assertTrue(ll.vague("be, careful; now!"))

    def test_rejects_bad_id(self):
        for bad in ("../x", "a/b", "..", " -x", "X", "a b", "a_b", "x.md", "", "a\\b"):
            with self.subTest(id=bad):
                self.assertIn("--id must match", self.err(self.with_flag("--id", bad)))
        self.assertFalse(os.path.exists(self.led))
        for good in ("a", "0a-b-1"):
            self.assertEqual(self.run_main(*self.with_flag("--id", good))[0], 0)


class Paths(unittest.TestCase):
    def test_default_next_to_script(self):
        with unittest.mock.patch.dict(os.environ):
            os.environ.pop("LEARNING_MISSES", None)
            os.environ.pop("LEARNING_LEDGER", None)
            self.assertEqual(ll.misses_path(), ll.MISSES)
            self.assertEqual(ll.ledger_dir(), ll.LEDGER)
            self.assertTrue(os.path.normpath(ll.MISSES).endswith(os.path.join("learning", "misses.jsonl")))
            self.assertTrue(os.path.normpath(ll.LEDGER).endswith(os.path.join("learning", "ledger")))

    def test_env_overrides_and_empty_means_default(self):
        with unittest.mock.patch.dict(os.environ, {"LEARNING_MISSES": "/x/m.jsonl", "LEARNING_LEDGER": "/x/led"}):
            self.assertEqual((ll.misses_path(), ll.ledger_dir()), ("/x/m.jsonl", "/x/led"))
        with unittest.mock.patch.dict(os.environ, {"LEARNING_MISSES": "", "LEARNING_LEDGER": ""}):
            self.assertEqual((ll.misses_path(), ll.ledger_dir()), (ll.MISSES, ll.LEDGER))

    def test_repeat_rate_line_and_load_follow_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            log, led = os.path.join(tmp, "own.jsonl"), os.path.join(tmp, "own")
            ll.record(led, log, "own-1", "r", "a", "ci-red", "check", "w", "y", "n")
            with unittest.mock.patch.dict(os.environ, {"LEARNING_MISSES": log, "LEARNING_LEDGER": led}):
                self.assertEqual(ll.repeat_rate_line(), "Repeat rate: 0% (0 repeats of 1 recorded misses)")
                self.assertEqual([l["id"] for l in ll.load()], ["own-1"])


if __name__ == "__main__":
    unittest.main()
