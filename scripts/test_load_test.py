import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

import load_test as lt
from botvaerk_forge.fake import FakeForge

SOURCE = {"version": "1.2.3", "commit": "a" * 40}


class Forge(FakeForge):
    """The fake, with issues that carry the times and state the host would give them."""

    private = True

    def create_issue(self, title, body, labels=None):
        issue = super().create_issue(title, body, labels)
        issue.update(state="open", created_at="2026-12-01T10:00:00Z")
        return issue


def prepare(forge, agents=2, dry_run=False, own=(), run="r1", setup=None):
    out = io.StringIO()
    lt.prepare(forge, run, agents, dry_run, out, source=SOURCE, own=set(own), setup=setup)
    return out.getvalue().splitlines()


def land(forge, issue, merged="2026-12-01T12:00:00Z", base="main"):
    """A merged PR for `issue`: 10 minutes built, reviewed after 20, labelled 5 later, merged at `merged`."""
    n = 100 + issue
    forge.issues[issue]["state"] = "closed"
    forge.prs[n] = {"number": n, "body": f"Closes #{issue}", "created_at": "2026-12-01T10:30:00Z", "merged_at": merged,
                    "state": "closed", "base": {"ref": base}, "head": {"ref": "x", "sha": f"s{n}"}}
    forge.commit_lists[n] = [{"commit": {"author": {"date": "2026-12-01T10:20:00Z"}}}]
    forge.comments[n] = [{"body": "### QA report\nOverall: PASS", "author_association": "MEMBER", "user": {"login": "q"},
                          "created_at": "2026-12-01T10:50:00Z"}]
    forge.events[n] = [{"event": "labeled", "label": {"name": "merge:ready"}, "created_at": "2026-12-01T10:55:00Z"}]
    forge.commit_checks[f"s{n}"] = [{"name": "repo checks", "started_at": "2026-12-01T10:30:00Z",
                                     "completed_at": "2026-12-01T10:34:00Z"}]


def result(agents, rate, tokens=None, commit="a" * 40, start="2026-12-01T10:00:00Z", landed=8):
    return {"run": f"r{agents}", "agents": agents, "version": "1.2.3", "commit": commit, "start": start, "planned": 8,
            "landed": landed, "changes_per_hour": rate, "tokens_per_landed_change": tokens,
            "median_minutes": dict.fromkeys(lt.STAGES)}


def rows(text):
    return [[c.strip() for c in line.strip("|").split("|")] for line in text.splitlines() if re_row(line)]


def re_row(line):
    return line.startswith("| ") and line[2].isdigit()


class Prepare(unittest.TestCase):
    def test_files_eight_and_shares_them_out(self):
        forge = Forge()
        lines = prepare(forge, agents=4)
        self.assertEqual(len(forge.issues), 8)
        self.assertEqual([l.split(":")[0] for l in lines], [f"agent {n}" for n in (1, 2, 3, 4)] * 2)
        self.assertEqual(forge.issues[1]["labels"], [{"name": "load-test:r1"}])
        self.assertIn("load_test/r1/test_clamp.py", forge.issues[1]["body"])

    def test_twice_makes_nothing_twice_and_fills_gaps(self):
        forge = Forge()
        first = prepare(forge)
        forge.writes.clear()
        self.assertEqual(prepare(forge), first)
        self.assertEqual(forge.writes, [])
        del forge.issues[3]
        prepare(forge)
        self.assertEqual([w[0] for w in forge.writes], ["create_label", "create_issue"])

    def test_each_run_has_its_own_folder(self):
        forge = Forge()
        prepare(forge)
        prepare(forge, run="r2")
        self.assertEqual(len(forge.issues), 16)
        self.assertIn("load_test/r2/clamp.py", forge.issues[9]["body"])
        self.assertNotIn("load_test/r1/", forge.issues[9]["body"])

    def test_setup_is_recorded_and_fixed_for_a_run(self):
        forge, setup = Forge(), {"model": "m1", "reviewer": "m2", "setup": "a --> b"}
        prepare(forge, setup=setup)
        r = lt.measure(forge, "r1")
        self.assertEqual({k: r[k] for k in lt.SETUP}, setup)
        prepare(forge)  # nothing said: what was recorded stays
        with self.assertRaisesRegex(lt.Refused, "another model"):
            prepare(forge, setup={"model": "m3"})

    def test_another_agent_count_is_refused(self):
        forge = Forge()
        prepare(forge)
        with self.assertRaisesRegex(lt.Refused, "prepared for 2"):
            prepare(forge, agents=4)

    def test_dry_run_writes_nothing(self):
        forge = Forge()
        self.assertIn("would file clamp", prepare(forge, dry_run=True)[0])
        self.assertEqual(forge.writes, [])

    def test_refuses_public_and_own_repository(self):
        public = Forge()
        public.private = False
        for forge, own, why in ((public, (), "public"), (Forge(repo="O/R"), ("o/r",), "lives in"),
                                (Forge(texts={("scripts/load_test.py", None): "x"}), (), "lives in")):
            for dry_run in (False, True):
                with self.assertRaisesRegex(lt.Refused, why):
                    prepare(forge, own=own, dry_run=dry_run)
            self.assertEqual(forge.writes, [])

    def test_own_repositories_come_from_the_remotes(self):
        remotes = "origin\thttps://host.example/Me/Tool.git (fetch)\nup\tgit@host.example:a/b (push)"
        with mock.patch.object(lt, "git", lambda *a, **k: remotes):
            self.assertEqual(lt.own_repos(), {"me/tool", "a/b"})


    def test_version_is_the_plugins_else_the_toolkits_else_unknown(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(lt.source_version(d), {"version": None, "commit": None})
            for path, text, want in (("toolkit/VERSION", "0.4.0\n", "0.4.0"),
                                     ("plugins/botvaerk/.claude-plugin/plugin.json", '{"version": "0.15.0"}', "0.15.0")):
                os.makedirs(os.path.join(d, os.path.dirname(path)))
                with open(os.path.join(d, path), "w", encoding="utf-8") as f:
                    f.write(text)
                self.assertEqual(lt.source_version(d)["version"], want)


class Measure(unittest.TestCase):
    def setUp(self):
        self.forge = Forge()
        prepare(self.forge)

    def test_complete_run(self):
        for n in range(1, 9):
            land(self.forge, n)
        r = lt.measure(self.forge, "r1", {"total": 8000})
        self.assertEqual((r["agents"], r["version"], r["commit"]), (2, "1.2.3", "a" * 40))
        self.assertEqual((r["start"], r["end"]), ("2026-12-01T10:00:00Z", "2026-12-01T12:00:00Z"))
        self.assertEqual((r["landed"], r["unlanded"], r["changes_per_hour"]), (8, [], 4.0))
        self.assertEqual(list(r["median_minutes"].values()), [20.0, 10.0, 4.0, 20.0, 70.0])
        self.assertEqual((r["tokens"], r["tokens_per_landed_change"]), (8000, 1000))
        self.assertNotIn(self.forge.repo, json.dumps(r))  # a saved result must not name the test repository

    def test_running_run_has_no_end_and_no_rate(self):
        land(self.forge, 1)
        land(self.forge, 2, base="other")  # not on the default branch: not landed
        r = lt.measure(self.forge, "r1")
        self.assertEqual((r["end"], r["changes_per_hour"], r["tokens"], r["tokens_per_landed_change"]), (None,) * 4)
        self.assertEqual((r["landed"], len(r["unlanded"])), (1, 7))

    def test_given_up_changes_are_counted_and_end_the_run(self):
        for n in range(1, 8):
            land(self.forge, n)
        self.forge.issues[8].update(state="closed", closed_at="2026-12-01T14:00:00Z")
        r = lt.measure(self.forge, "r1")
        self.assertEqual((r["end"], r["landed"], r["changes_per_hour"]), ("2026-12-01T14:00:00Z", 7, 1.75))
        self.assertEqual(r["unlanded"], [{"change": "snake_case", "issue": 8, "state": "closed"}])

    def test_what_is_not_there_is_null(self):
        land(self.forge, 1)
        self.forge.comments[101] = self.forge.events[101] = []
        self.forge.commit_checks.clear()
        r = lt.measure(self.forge, "r1")
        self.assertEqual(list(r["median_minutes"].values()), [20.0, 10.0, None, None, None])
        self.assertEqual(r["measured_changes"]["waiting for CI"], 0)

    def test_wait_to_start_ends_at_the_first_commit_or_pr(self):
        land(self.forge, 1)
        self.forge.prs[200] = {"number": 200, "body": "Closes #1", "created_at": "2026-12-01T10:05:00Z",
                               "state": "closed", "base": {"ref": "main"}}  # a first try, given up
        self.assertEqual(lt.measure(self.forge, "r1")["median_minutes"]["waiting to start"], 5.0)
        self.forge.commit_lists.clear()
        self.assertIsNone(lt.measure(self.forge, "r1")["median_minutes"]["waiting to start"])

    def test_issues_never_filed_leave_the_run_without_an_end(self):
        del self.forge.issues[8]
        for n in range(1, 8):
            land(self.forge, n)
        r = lt.measure(self.forge, "r1")
        self.assertEqual((r["end"], r["unlanded"][0]["state"]), (None, "not filed"))

    def test_tokens(self):
        self.assertEqual(lt.token_total({"per_agent": [1, 2]}, 2), 3)
        for data in ({"per_agent": [1]}, {"per_agent": [1, None]}, {"total": None}):
            self.assertIsNone(lt.token_total(data, 2))
        for bad in ([], {"total": -1}, {"total": True}, {"per_agent": 5}, {"tokens": 1}):
            with self.assertRaises(lt.Refused):
                lt.token_total(bad, 2)

    def test_command_line(self):
        out = io.StringIO()
        self.assertEqual(lt.main(["measure", "--repo", "o/r", "--run", "r1"], out=out, forge=self.forge), 0)
        self.assertEqual(json.loads(out.getvalue())["landed"], 0)
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lt.main(["measure", "--repo", "o/r", "--run", "nothing"], forge=self.forge), 2)


class Page(unittest.TestCase):
    def test_speed_up_and_token_cost_against_one_agent(self):
        table = rows(lt.render([result(1, 2.0, 100), result(2, 3.0, 150), result(4, 3.0, 400)]))
        self.assertEqual([r[4] for r in table], ["1.00x", "1.50x", "1.50x"])
        self.assertEqual([r[6] for r in table], ["1.00x", "1.50x", "4.00x"])

    def test_repeats_are_medians_and_unknown_stays_unknown(self):
        table = rows(lt.render([result(2, 1.0, landed=7), result(2, 3.0), result(2, None)]))
        self.assertEqual(table[0][:2], ["1", "not measured"])
        self.assertEqual(table[1][1:7], ["3", "23/24", "2.00 (1.00 to 3.00)", "-", "-", "-"])

    def test_difference_from_the_previous_version(self):
        old = [result(1, 2.0, 100)]
        new = [result(1, 2.5, 80, commit="b" * 40, start="2026-12-02T10:00:00Z")]
        text = lt.render(new + old)
        self.assertLess(text.index("commit aaaaaaaaaa"), text.index("commit bbbbbbbbbb"))
        self.assertEqual(rows(text)[3][-2:], ["+0.50", "-20"])

    def test_warns_when_compared_rows_differ_in_setup(self):
        same = [{**result(n, 1.0), "model": "m1"} for n in (1, 2)]
        self.assertNotIn("Warning", lt.render(same))
        self.assertIn("model m1; reviewer unknown; setup unknown", lt.render(same))
        self.assertIn("runs of this version differ in model", lt.render([same[0], {**same[1], "model": "m2"}]))
        later = {**result(1, 1.0, commit="b" * 40, start="2026-12-02T10:00:00Z"), "model": "m1", "setup": "x\n<y"}
        text = lt.render(same + [later])
        self.assertIn("with 1 agents, this and the previous version differ in setup", text)
        self.assertIn("setup x &lt;y", text)

    def test_page_from_files(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "page.md")
            args = ["page", "--results", os.path.join(d, "none"), "--out", out]
            self.assertEqual(lt.main(args), 0)
            self.assertIn("Not measured yet.", lt.read(out))
            self.assertNotIn("|", lt.read(out))
            with open(os.path.join(d, "r.json"), "w", encoding="utf-8") as f:
                json.dump(result(1, 2.0), f)
            args[2] = d
            self.assertEqual(lt.main(args), 0)
            self.assertIn("2.00", lt.read(out))
            with open(os.path.join(d, "bad.json"), "w", encoding="utf-8") as f:
                f.write("{}")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(lt.main(args), 2)


if __name__ == "__main__":
    unittest.main()
