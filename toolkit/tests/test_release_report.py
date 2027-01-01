"""Offline tests of botvaerk_release against a small fake of the GitHub REST API."""
import json
import os
import tempfile
import unittest

import botvaerk_release as rr
from botvaerk_forge.client import ApiError

HEAD = "a" * 40
BASE = "f" * 40   # a commit of the base branch, not in any PR commit list


def qa(by="Opus 5.5", built="Sonnet 5.5", verdict="PASS", head=HEAD[:7]):
    return f"### QA report\nQA by: QA thread | {by}\nBuilt by: Build thread | {built}\nReviewed head: {head}\n\nVerdict: {verdict}\n"


def run(name, conclusion="success", **kw):
    return {"id": kw.pop("id", 1), "name": name, "status": kw.pop("status", "completed"), "conclusion": conclusion,
            "started_at": kw.pop("started_at", None), "output": kw}


GREEN = [run("tests"), run("security"), run("merge-gate"), run("mutation", summary="Mutation score: 87% of 40")]


class FakeApi:
    repo = "o/r"

    def __init__(self, prs, issues=None):
        self.prs, self.issues, self.calls = prs, issues or {}, []

    def get(self, path):
        self.calls.append(path)
        parts = path.split("/")   # ['', 'repos', 'o', 'r', 'pulls', '5']
        kind = parts[4]
        n = int(parts[5])
        if kind == "pulls":
            return self.prs[n]["pr"]
        if kind == "issues" and path.endswith("/parent"):
            parent = self.issues.get(n, {}).get("parent")
            if not parent:
                raise ApiError(404, "No parent issue found")
            return {"title": parent}
        return {"title": self.issues.get(n, {}).get("title", f"issue {n}"), "milestone": self.issues.get(n, {}).get("milestone")}

    def paged(self, path, key=None):
        self.calls.append(path)
        parts = path.split("/")
        if parts[4] == "pulls" and parts[6] == "commits":
            n = int(parts[5])
            rows, head = self.prs[n]["commits"], self.prs[n]["pr"]["head"]["sha"]
            shas = [(c[2] if len(c) > 2 and c[2] else head if i == len(rows) - 1 else f"{i:07d}" + "0" * 33) for i, c in enumerate(rows)]
            out = []
            for i, c in enumerate(rows):
                if len(c) > 3:   # explicit parent shas
                    parents = list(c[3])
                else:   # a chain: each commit on the one before, the first on the base; a merge also has a parent from the base
                    parents = ([shas[i - 1]] if i else [BASE]) + ([f"{i:07d}" + "9" * 33] if c[1] == 2 else [])
                out.append({"sha": shas[i], "parents": [{"sha": x} for x in parents], "commit": {"committer": {"date": c[0]}}})
            return out
        if parts[4] == "commits":
            n = next(n for n, p in self.prs.items() if p["pr"]["head"]["sha"] == parts[5])
            return self.prs[n]["runs"]
        n = int(parts[5])
        return [{"filename": f, "additions": 3} for f in self.prs[n]["files"]] if parts[6] == "files" else \
            [c if isinstance(c, dict) else {"body": c} for c in
             ({"author_association": "OWNER", "created_at": "2026-01-02T11:00:00Z", **(c if isinstance(c, dict) else {"body": c})}
              for c in self.prs[n]["comments"])]


def pr(n, title="feat: add thing", body="", comments=(qa(),), runs=GREEN, files=("app/x.py",), labels=(), ref=None,
       merged="2026-01-02T12:00:00Z", user="duroflex", head_repo="o/r", commit_date=None, merge_sha=None, commits=None):
    return {"pr": {"number": n, "html_url": f"https://github.com/o/r/pull/{n}", "title": title, "body": body,
                   "user": {"login": user}, "labels": [{"name": x} for x in labels], "created_at": "2026-01-02T10:00:00Z",
                   "merged_at": merged, "merge_commit_sha": merge_sha,
                   "head": {"sha": HEAD[:-1] + str(n), "ref": ref or f"claude/feat-{n}-x", "repo": {"full_name": head_repo}},
                   "base": {"repo": {"full_name": "o/r"}}},
            "commits": commits or [(commit_date or "2026-01-02T09:00:00Z", 1)], "runs": list(runs), "comments": list(comments), "files": list(files)}


def fix_head(c, p):
    sha = p["pr"]["head"]["sha"][:7]
    return {**c, "body": c["body"].replace(HEAD[:7], sha)} if isinstance(c, dict) else c.replace(HEAD[:7], sha)


def report(prs, issues=None, **cfg_over):
    cfg = rr.load_config()
    cfg.update(cfg_over)
    for p in prs.values():   # reviewed head must match: fix up QA comments that use the default head
        p["comments"] = [fix_head(c, p) for c in p["comments"]]
    api = FakeApi(prs, issues)
    facts = rr.gather(api, list(prs), cfg)
    return facts, rr.render(facts, cfg), api


def note(body, assoc="OWNER", created="2026-01-02T11:00:00Z"):
    return {"body": body, "author_association": assoc, "created_at": created}


def section(md, title):
    return md.split(f"## {title}\n", 1)[1].split("\n## ", 1)[0]


class ReleaseReportTest(unittest.TestCase):
    def test_clean_release_has_the_empty_attention_line(self):
        _, md, _ = report({1: pr(1), 2: pr(2, title="fix: stop crash")})
        self.assertIn("Nothing needs your attention: every change has a passing independent QA and green checks.", md)
        self.assertTrue(md.index("Needs your attention") < md.index("What changes for users"))

    def test_missing_qa(self):
        _, md, _ = report({1: pr(1, comments=())})
        self.assertIn("has no QA report", section(md, "Needs your attention"))

    def test_failed_qa(self):
        _, md, _ = report({1: pr(1, comments=(qa(verdict="FAIL"),))})
        self.assertIn("QA said FAIL", section(md, "Needs your attention"))

    def test_same_model_qa(self):
        _, md, _ = report({1: pr(1, comments=(qa(by="Sonnet 5.5", built="sonnet-5.5"),))})
        self.assertIn("same model that built it", section(md, "Needs your attention"))

    def test_reviewed_head_forms_match_the_gate(self):
        from botvaerk_gate.merge_gate import reviewed_sha
        for text in ("Reviewed head: abcdef1", "**Reviewed head:** `ABCDEF1`", "- Reviewed head: abcdef1"):
            self.assertEqual(reviewed_sha(text), "abcdef1", text)
        for text in ("Reviewed head: abc", "Reviewed head:", "no line", "Reviewed head: " + "a" * 41):
            self.assertIsNone(reviewed_sha(text), text)
        _, md, _ = report({1: pr(1, comments=("### QA report\nQA by: x | Opus 5.5\n**Reviewed head:** 0000000\nVerdict: PASS\n",))})
        self.assertIn("older version", section(md, "Needs your attention"))

    def test_unknown_builder_model_and_stale_qa(self):
        old = "### QA report\nQA by: x | Opus 5.5\nReviewed head: 0000000\nVerdict: PASS\n"
        _, md, _ = report({1: pr(1, comments=(old,))})
        att = section(md, "Needs your attention")
        self.assertIn("can't tell if QA was independent", att)
        self.assertIn("older version", att)

    def test_red_and_missing_check(self):
        runs = [run("tests", "failure"), run("security", "skipped"), run("merge-gate")]
        _, md, _ = report({1: pr(1, runs=runs)})
        att = section(md, "Needs your attention")
        self.assertIn('check "tests" failed', att)
        self.assertIn('check "security" did not run', att)
        self.assertNotIn("merge gate", att)

    def test_newest_run_decides(self):
        runs = [run("tests", "failure", id=1), run("tests", "success", id=2), run("security", "success", id=1),
                run("security", "cancelled", id=2), run("merge-gate", "success", id=1), run("merge-gate", "skipped", id=2)]
        facts, _, _ = report({1: pr(1, runs=runs)})
        self.assertEqual(facts[0]["checks"], {"tests": "pass", "security": "fail", "merge gate": "pass", "mutation": "missing"})

    def test_reverted_and_waiver(self):
        p = pr(1, labels=("merge:reverted", "risk:accepted"), body="Risk register: unchanged because small.")
        _, md, _ = report({1: p})
        att = section(md, "Needs your attention")
        self.assertIn("was reverted", att)
        self.assertIn("label risk:accepted", att)
        self.assertNotIn("Risk register", md)   # a stated reason is not an acceptance
        self.assertIn("reverted", section(md, "After deploy, watch"))
        self.assertIn("Reverted: 1", section(md, "Effort"))

    def test_grouping_by_outcome_parent_then_milestone(self):
        prs = {1: pr(1, body="Closes #10"), 2: pr(2, title="fix: y", body="Closes #11"), 3: pr(3, body="Closes #12"),
               4: pr(4, title="feat(ui): z")}
        issues = {10: {"parent": "Onboarding works"}, 11: {"parent": "Onboarding works"}, 12: {"title": "t", "milestone": {"title": "M1"}}}
        facts, md, _ = report(prs, issues)
        self.assertEqual([f["outcome"] for f in facts], ["Onboarding works", "Onboarding works", "M1", None])
        users = section(md, "What changes for users")
        self.assertEqual(users.count("**Onboarding works**"), 1)
        self.assertIn("- Fix: Y ([#2]", users)
        self.assertTrue(users.index("**M1**") < users.index("**Other changes**"))
        self.assertNotIn("feat(ui)", users)

    def test_chores_and_syncs_are_collapsed(self):
        prs = {1: pr(1), 2: pr(2, title="chore: tidy", comments=()), 3: pr(3, title="docs: words", comments=()),
               4: pr(4, title="chore: sync main into next (#563)", comments=(), ref="main", user="github-actions[bot]")}
        facts, md, _ = report(prs)
        self.assertEqual([f["kind"] for f in facts], ["feature", "chore", "chore", "sync"])
        users = section(md, "What changes for users")
        self.assertIn("Behind the scenes: 3 small changes", users)
        self.assertIn("<details>", users)
        self.assertNotIn("Tidy (", users.split("<details>")[0])
        self.assertNotIn("#4", section(md, "Needs your attention"))   # sync needs no QA
        self.assertNotIn("#4", section(md, "Quality evidence"))
        self.assertIn("1 sync from main", section(md, "Effort"))

    def test_syncs_are_out_of_watch_and_table_but_red_checks_show(self):
        red = [run("tests"), run("security"), run("merge-gate", "failure")]
        policy = red + [run("branch-policy", "failure")]
        cfg = dict(checks={"tests": "tests", "mutation": "mutation", "security": "security", "merge gate": "merge-gate",
                           "branch policy": "branch-policy"},
                   required_checks=["tests", "security", "merge gate", "branch policy"])
        ok = GREEN + [run("branch-policy")]
        prs = {1: pr(1, runs=ok), 2: pr(2, title="Sync main into next", comments=(), runs=ok, ref="main", files=("deploy/a.yaml",)),
               3: pr(3, title="chore: sync main into next (#5)", comments=(), runs=policy, ref="main", files=(".github/x.yml",)),
               4: pr(4, title="MERGE COMMIT ONLY: sync main into next", comments=(), runs=red, ref="main")}
        facts, md, _ = report(prs, **cfg)
        self.assertEqual([f["kind"] for f in facts], ["feature", "sync", "sync", "sync"])
        att = section(md, "Needs your attention")
        self.assertNotIn("#2]", att)                                        # merge-gate red alone is exempt on a sync
        self.assertIn('#3]', att)
        self.assertIn('check "branch policy" failed', att)
        self.assertNotIn("merge gate", att.split("#3]")[1].split("\n")[0])
        self.assertIn('#4]', att)                                           # #4: branch policy missing (did not run)
        self.assertNotIn("no QA", att)
        for title in ("After deploy, watch", "Quality evidence"):
            for n in "234":
                self.assertNotIn(f"#{n}]", section(md, title))
        self.assertIn("3 syncs from main", section(md, "Effort"))
        self.assertIn("checks: 2 not green", md.splitlines()[0])

    def test_a_sync_is_only_a_same_repo_pr_from_the_default_branch(self):
        prs = {1: pr(1, title="Sync main into next", comments=()),                    # by title: not a sync
               2: pr(2, title="chore: sync main into next (#12)", comments=()),
               3: pr(3, title="feat: x", ref="main", head_repo="fork/r", comments=()),   # a fork's main
               4: pr(4, title="feat: y", ref="main", comments=())}
        facts, md, _ = report(prs)
        self.assertEqual([f["kind"] for f in facts], ["feature", "chore", "feature", "sync"])
        att = section(md, "Needs your attention")
        for n in (1, 2, 3):
            self.assertIn(f"#{n}]", att)
        self.assertNotIn("#4]", att)
        self.assertIn("1 sync from main", section(md, "Effort"))
        with self.assertRaises(ValueError):
            with tempfile.TemporaryDirectory() as d:
                path = os.path.join(d, "c.json")
                with open(path, "w") as f:
                    json.dump({"release_report": {"sync_title_regexes": []}}, f)
                rr.load_config(path)

    def test_only_trusted_authors_count_for_qa(self):
        fake = note(qa(), assoc="NONE")
        facts, md, _ = report({1: pr(1, comments=(note(qa(verdict="FAIL")), fake))})
        self.assertEqual(facts[0]["qa"]["state"], "fail")
        self.assertIn("QA said FAIL", section(md, "Needs your attention"))
        _, md, _ = report({1: pr(1, comments=(note(qa(), assoc="CONTRIBUTOR"),))})
        self.assertIn("no QA report from a trusted reviewer", section(md, "Needs your attention"))
        _, md, _ = report({1: pr(1, comments=())})
        self.assertNotIn("trusted", section(md, "Needs your attention"))
        for assoc in ("MEMBER", "COLLABORATOR"):
            _, md, _ = report({1: pr(1, comments=(note(qa(), assoc=assoc),))})
            self.assertIn("Nothing needs", md)
        _, md, _ = report({1: pr(1, comments=(note(qa(), assoc="MEMBER"),))}, qa_trusted_associations=["OWNER"])
        self.assertIn("trusted reviewer", md)

    def test_model_family_comparison(self):
        same = [("Opus 5.5", "claude-opus-5-5"), ("claude-opus-5-5", "Claude Opus 5.5"), ("Opus", "claude-opus-5-5"),
                ("claude-opus", "Opus 4"), ("SONNET 5", "sonnet")]
        for by, built in same:
            _, md, _ = report({1: pr(1, comments=(qa(by=by, built=built),))})
            self.assertIn("same model that built it", section(md, "Needs your attention"), (by, built))
        other = [("Opus 5.5", "claude-sonnet-5-5"), ("Opus 5.5", "Opus 4.5"), ("Haiku", "Fable 5"), ("opus 5", "claude-opus-4-1")]
        for by, built in other:
            _, md, _ = report({1: pr(1, comments=(qa(by=by, built=built),))})
            self.assertIn("Nothing needs", md, (by, built))
        for by, built in (("GPT-x", "Sonnet 5"), ("Opus 5", "someone")):
            _, md, _ = report({1: pr(1, comments=(qa(by=by, built=built),))})
            self.assertIn("can't tell if QA was independent", md)

    def test_builder_model_from_body_first(self):
        p = pr(1, body="Built by: B | claude-opus-5-5", comments=(qa(by="claude-opus-5-5", built="claude-sonnet-5-5"),))
        _, md, _ = report({1: p})
        self.assertIn("same model", section(md, "Needs your attention"))
        p = pr(1, body="", comments=(qa(by="claude-opus-5-5", built="claude-sonnet-5-5"),))   # no body line: the comment's counts
        _, md, _ = report({1: p})
        self.assertIn("Nothing needs", md)

    def test_qa_without_who(self):
        _, md, _ = report({1: pr(1, comments=("### QA report\nBuilt by: B | Sonnet 5.5\nVerdict: PASS\n",))})
        self.assertIn("QA report doesn't say who checked", section(md, "Needs your attention"))
        self.assertIn("see above", section(md, "Quality evidence"))

    def test_qa_older_than_last_change(self):
        no_head = "### QA report\nQA by: Q | Opus 5.5\nBuilt by: B | Sonnet 5.5\nVerdict: PASS\n"
        old = pr(1, comments=(note(no_head, created="2026-01-02T08:00:00Z"),), commit_date="2026-01-02T09:00:00Z")
        facts, md, api = report({1: old})
        self.assertIn("QA was done before the last change", section(md, "Needs your attention"))
        self.assertIn("/repos/o/r/pulls/1/commits", api.calls)
        new = pr(1, comments=(note(no_head, created="2026-01-02T10:00:00Z"),), commit_date="2026-01-02T09:00:00Z")
        _, md, _ = report({1: new})
        self.assertIn("Nothing needs", md)
        _, md, _ = report({1: pr(1, comments=(qa(head="0000000"),))})
        self.assertIn("older version", md)   # Reviewed head check stays

    def test_base_merge_after_qa_is_not_a_change(self):
        no_head = "### QA report\nQA by: Q | Opus 5.5\nBuilt by: B | Sonnet 5.5\nVerdict: PASS\n"
        qa_note = (note(no_head, created="2026-01-02T10:00:00Z"),)
        merge_only = [("2026-01-02T09:00:00Z", 1), ("2026-01-02T11:00:00Z", 2)]
        _, md, _ = report({1: pr(1, comments=qa_note, commits=merge_only)})
        self.assertIn("Nothing needs", md)
        real = [("2026-01-02T09:00:00Z", 1), ("2026-01-02T11:00:00Z", 2), ("2026-01-02T12:00:00Z", 1)]
        _, md, _ = report({1: pr(1, comments=qa_note, commits=real)})
        self.assertIn("QA was done before the last change", section(md, "Needs your attention"))
        _, md, _ = report({1: pr(1, comments=qa_note, commits=[("2026-01-02T11:00:00Z", 2)])})   # all merges
        self.assertIn("Nothing needs", md)

    def test_verdict_lines(self):
        base = "### QA report\nQA by: Q | Opus 5.5\nBuilt by: B | Sonnet 5.5\n"
        for line, state in (("Verdict: PASS", "pass"), ("Overall: PASS", "pass"), ("**Verdict:** PASS", "pass"),
                            ("**Overall: FAIL**", "fail"), ("- Overall: **PASS**", "pass"), ("> Verdict: fail", "fail"),
                            ("Overall: CONCERNS", "noverdict"), ("Overall: <PASS or FAIL, one word>", "noverdict"), ("no verdict here", "noverdict")):
            facts, md, _ = report({1: pr(1, comments=(note(base + line + "\n"),))})
            self.assertEqual(facts[0]["qa"]["state"], state, line)
            if state == "noverdict":
                self.assertIn("QA report has no verdict", section(md, "Needs your attention"))
                self.assertNotIn("has no QA report", section(md, "Needs your attention"))
                self.assertIn("no verdict", section(md, "Quality evidence"))
        # the verdict word comes first: notes after it do not matter
        for line, state in (("Verdict: PASS (2 minor)", "pass"), ("Verdict: PASS with minors", "pass"), ("Verdict: FAIL, see B1", "fail"),
                            ("Verdict: PASSED", "noverdict"), ("Verdict: CONCERNS", "noverdict")):
            facts, _, _ = report({1: pr(1, comments=(note(base + line + "\n"),))})
            self.assertEqual(facts[0]["qa"]["state"], state, line)
        # several lines that disagree: no verdict (the merge gate calls this INVALID); lines that agree are fine
        for lines in ("Verdict: FAIL\nVerdict: PASS\n", "Overall: FAIL\n\nVerdict: PASS\n", "Verdict: PASS\nVerdict: CONCERNS\n"):
            facts, md, _ = report({1: pr(1, comments=(note(base + lines),))})
            self.assertEqual(facts[0]["qa"]["state"], "noverdict", lines)
            self.assertIn("QA report has no verdict", section(md, "Needs your attention"))
        facts, _, _ = report({1: pr(1, comments=(note(base + "Overall: PASS\nVerdict: PASS\n"),))})
        self.assertEqual(facts[0]["qa"]["state"], "pass")

    def stale(self, commits, head=None, **kw):
        c = pr(1, comments=(note(qa(head=head or "b" * 7), created="2026-01-02T11:00:00Z"),), commits=commits, **kw)
        facts, md, _ = report({1: c})
        return "older version" in section(md, "Needs your attention"), facts, md

    def test_staleness_is_by_ancestry_not_dates(self):
        R, X, B1, M = "b" * 40, "c" * 40, "d" * 40, "e" * 40
        # QA's probe D: a parallel branch X (made before R) is merged in after QA: the merge has both parents in the list
        stale, *_ = self.stale([("2026-01-02T10:20:00Z", 1, X, [BASE]), ("2026-01-02T10:30:00Z", 1, R, [BASE]), ("2026-01-02T11:20:00Z", 2, M, [R, X])])
        self.assertTrue(stale)
        # probe G: a commit with a backdated committer date, pushed after QA
        stale, *_ = self.stale([("2026-01-02T10:30:00Z", 1, R, [BASE]), ("2026-01-02T10:00:00Z", 1, X, [R])])
        self.assertTrue(stale)
        # a base merge after QA (one parent is outside the list): not a change, whatever the dates say
        stale, *_ = self.stale([("2026-01-02T10:30:00Z", 1, R, [BASE]), ("2026-01-02T09:00:00Z", 2, M, [R, "9" * 40])])
        self.assertFalse(stale)
        # several base merges in a row, and a base merge in the middle of what QA saw
        stale, *_ = self.stale([("2026-01-02T08:00:00Z", 2, B1, [BASE, "9" * 40]), ("2026-01-02T10:30:00Z", 1, R, [B1]),
                                ("2026-01-02T11:20:00Z", 2, M, [R, "8" * 40])])
        self.assertFalse(stale)
        # a real commit after QA
        stale, *_ = self.stale([("2026-01-02T10:30:00Z", 1, R, [BASE]), ("2026-01-02T11:20:00Z", 1, X, [R])])
        self.assertTrue(stale)
        # a real commit that QA saw, before the reviewed one: not stale; the head is a later base merge
        stale, *_ = self.stale([("2026-01-02T12:00:00Z", 1, X, [BASE]), ("2026-01-02T10:00:00Z", 1, R, [X]), ("2026-01-02T13:00:00Z", 2, M, [R, "9" * 40])])
        self.assertFalse(stale)
        # reviewed commit not in the list (more than 250 commits): can't confirm
        stale, *_ = self.stale([("2026-01-02T10:30:00Z", 1, X, [BASE])])
        self.assertTrue(stale)

    def test_report_without_reviewed_head_is_marked_in_the_table_only(self):
        no_head = "### QA report\nQA by: Q | Opus 5.5\nBuilt by: B | Sonnet 5.5\nVerdict: PASS\n"
        _, md, _ = report({1: pr(1, comments=(note(no_head, created="2026-01-02T10:00:00Z"),)), 2: pr(2)})
        rows = {l.split("|")[1].strip(): l for l in section(md, "Quality evidence").splitlines() if l.startswith("| [#")}
        self.assertIn("version not stated", next(v for k, v in rows.items() if "#1]" in k))
        self.assertNotIn("version not stated", next(v for k, v in rows.items() if "#2]" in k))
        self.assertIn("Nothing needs", md)   # not an Attention item
        self.assertIn("QA: 2/2 passed", md.splitlines()[0])

    def test_plugin_qa_template_verbatim(self):
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, "..", "..", "plugins", "botvaerk", "skills", "qa", "SKILL.md"), encoding="utf-8") as f:
            skill = f.read()
        template = skill.split("```\n### QA report", 1)[1].split("```", 1)[0]
        template = "### QA report" + template
        for overall in ("PASS", "FAIL"):
            body = template.replace("<PASS or FAIL, one word>", overall).replace("<thread> | <model>", "QA thread | Opus 5.5")
            body = body.replace("<full sha of the PR head you checked>", HEAD[:7])
            facts, md, _ = report({1: pr(1, comments=(note(body),))})
            self.assertEqual(facts[0]["qa"]["state"], overall.lower())
            self.assertNotIn("has no QA report", md)
        facts, md, _ = report({1: pr(1, comments=(note(template),))})   # placeholder left in: no verdict
        self.assertEqual(facts[0]["qa"]["state"], "noverdict")

    def test_qa_checked_before_the_push(self):
        no_head = "### QA report\nQA by: Q | Opus 5.5\nBuilt by: B | Sonnet 5.5\nVerdict: PASS\n"
        # committed at 10:50, pushed (checks started) at 11:05, QA at 11:00
        started = [run("tests", started_at="2026-01-02T11:05:00Z"), run("security", started_at="2026-01-02T11:06:00Z"), run("merge-gate")]
        late = pr(1, comments=(note(no_head, created="2026-01-02T11:00:00Z"),), commit_date="2026-01-02T10:50:00Z", runs=started)
        _, md, _ = report({1: late})
        self.assertIn("QA was done before the last change", section(md, "Needs your attention"))
        ok = pr(1, comments=(note(no_head, created="2026-01-02T11:30:00Z"),), commit_date="2026-01-02T10:50:00Z", runs=started)
        _, md, _ = report({1: ok})
        self.assertIn("Nothing needs", md)
        near = pr(1, comments=(note(no_head, created="2026-01-02T11:04:00Z"),), commit_date="2026-01-02T10:50:00Z", runs=started)
        _, md, _ = report({1: near})   # checks started 1 minute after QA: runner queue, not a later push
        self.assertIn("Nothing needs", md)
        # head is a base merge: its push time is not a change
        merged = pr(1, comments=(note(no_head, created="2026-01-02T11:00:00Z"),), runs=started,
                    commits=[("2026-01-02T10:00:00Z", 1), ("2026-01-02T11:04:00Z", 2)])
        _, md, _ = report({1: merged})
        self.assertIn("Nothing needs", md)
        # with a Reviewed head the push time is not used
        _, md, _ = report({1: pr(1, comments=(note(qa(), created="2026-01-02T11:00:00Z"),), runs=started)})
        self.assertIn("Nothing needs", md)

    def test_reviewed_head_ignores_base_merges(self):
        rev = "b" * 40
        qa_old = (note(qa(head=rev[:7]), created="2026-01-02T11:00:00Z"),)
        only_merge = [("2026-01-02T09:00:00Z", 1, rev), ("2026-01-02T11:30:00Z", 2)]
        _, md, _ = report({1: pr(1, comments=qa_old, commits=only_merge)})
        self.assertIn("Nothing needs", md)
        real = [("2026-01-02T09:00:00Z", 1, rev), ("2026-01-02T11:30:00Z", 2), ("2026-01-02T12:00:00Z", 1)]
        _, md, _ = report({1: pr(1, comments=qa_old, commits=real)})
        self.assertIn("QA looked at an older version", section(md, "Needs your attention"))
        _, md, _ = report({1: pr(1, comments=qa_old, commits=[("2026-01-02T09:00:00Z", 1)])})   # reviewed head not in the list
        self.assertIn("QA looked at an older version", md)

    def test_builder_line_with_several_models(self):
        for built in ("Sonnet 5.5 / Opus 5.5", "claude-sonnet-5-5, claude-opus-5-5", "Sonnet 5.5 and Opus 5.5"):
            _, md, _ = report({1: pr(1, comments=(qa(by="Opus 5.5", built=built),))})
            self.assertIn("same model that built it", section(md, "Needs your attention"), built)
        _, md, _ = report({1: pr(1, comments=(qa(by="Haiku", built="Sonnet 5.5 / Opus 5.5"),))})
        self.assertIn("Nothing needs", md)

    def test_only_success_passes(self):
        for conc in ("neutral", "cancelled", "timed_out", "action_required", "failure"):
            facts, _, _ = report({1: pr(1, runs=[run("tests"), run("security"), run("merge-gate", conc)])})
            self.assertEqual(facts[0]["checks"]["merge gate"], "fail", conc)
        for conc in ("skipped", "stale"):
            facts, md, _ = report({1: pr(1, runs=[run("tests"), run("security"), run("merge-gate", conc)])})
            self.assertEqual(facts[0]["checks"]["merge gate"], "missing", conc)
            self.assertIn('check "merge gate" did not run', md)
        runs = [run("tests"), run("security"), run("merge-gate", id=1), run("merge-gate", "skipped", id=2)]
        facts, _, _ = report({1: pr(1, runs=runs)})
        self.assertEqual(facts[0]["checks"]["merge gate"], "pass")          # docs-PR behaviour (default)
        facts, _, _ = report({1: pr(1, runs=runs)}, ignore_skipped_runs=False)
        self.assertEqual(facts[0]["checks"]["merge gate"], "missing")
        _, md, _ = report({1: pr(1, runs=[run("tests"), run("security"), run("merge-gate"), run("mutation", "skipped")])})
        self.assertIn("Nothing needs", md)   # not required: not flagged

    def test_revert_linked_without_label(self):
        prs = {1: pr(1, title="feat: thing", merge_sha="c0ffee1234567890"), 2: pr(2, title="feat: other"),
               3: pr(3, title="Revert \"feat: thing\"", body="This reverts commit c0ffee1234567890.", comments=()),
               5: pr(5, title="Revert x", body="Reverts #1", comments=(), merged=None)}
        _, md, _ = report(prs)
        eff = section(md, "Effort")
        self.assertIn("PR [#1](https://github.com/o/r/pull/1) was tried and undone", eff)
        self.assertEqual(eff.count("tried and undone in this release"), 1)

    def test_revert_pairing_is_strict(self):
        prs = {1: pr(1, title="feat: one", merge_sha="aaaaaaa1111111"), 2: pr(2, title="feat: two (#2)"), 3: pr(3, title="feat: three"),
               4: pr(4, title="fix: four"),
               # mentions #1 and #2 in prose, reverts only #3 by the body
               5: pr(5, title="Revert broken thing", body="Reverts #3, which broke what #2 relied on, see #1", comments=()),
               # quoted title of 2 (with the (#N) squash suffix)
               6: pr(6, title="Revert \"feat: two (#2)\"", comments=()),
               # a title that only mentions #4
               7: pr(7, title="Revert the flag from #4", comments=())}
        _, md, _ = report(prs)
        eff = section(md, "Effort")
        undone = [l for l in eff.splitlines() if "was tried and undone" in l]
        self.assertEqual(len(undone), 2)
        self.assertTrue(any("[#2]" in l and "[#6]" in l for l in undone))
        self.assertTrue(any("[#3]" in l and "[#5]" in l for l in undone))
        self.assertFalse(any("[#1]" in l or "[#4]" in l for l in undone))
        _, md, _ = report({1: pr(1, labels=("merge:reverted",)), 2: pr(2, title="Revert thing", body="Reverts #1, which broke what #3 relied on"),
                           3: pr(3, labels=("merge:reverted",))})
        att = section(md, "Needs your attention")
        self.assertNotIn("#1]", att)
        self.assertIn("#3]", att)   # not paired: still "was reverted"

    def test_revert_pairs_by_merge_commit_sha_in_body_or_title(self):
        sha = "eef658fcc20b6bcfa0969ca1ad8b3c397fc88408"
        prs = {1: pr(1, title="feat: pay", merge_sha=sha), 2: pr(2, title="feat: other", merge_sha="1abcdef" + "0" * 33),
               3: pr(3, title="docs: undo the throwaway test", body="Reverts the throwaway test from #453 (merge eef658f)", comments=()),
               4: pr(4, title="chore: revert 1abcdef again", comments=())}
        facts, md, _ = report(prs)
        eff = section(md, "Effort")
        undone = [l for l in eff.splitlines() if "was tried and undone" in l]
        self.assertEqual(len(undone), 2)
        self.assertTrue(any("[#1]" in l and "[#3]" in l for l in undone))
        self.assertTrue(any("[#2]" in l and "[#4]" in l for l in undone))
        self.assertNotIn("doesn't say what it undoes", md)
        users = section(md, "What changes for users")
        self.assertNotIn("Pay", users)
        # fewer than 7 hex characters, or a sha that matches no PR here: no pairing
        prs = {1: pr(1, title="feat: pay", merge_sha=sha), 2: pr(2, title="chore: revert pay", body="merge eef65 and 0123456789abcdef", comments=())}
        _, md, _ = report(prs)
        self.assertNotIn("tried and undone", md)

    def test_a_merged_revert_that_pairs_with_nothing_needs_attention(self):
        prs = {1: pr(1, title="feat: pay"), 2: pr(2, title="Revert the thing", body="it broke", comments=()),
               3: pr(3, title="docs: revert pay from next", comments=(), merged=None)}
        _, md, _ = report(prs)
        att = section(md, "Needs your attention")
        self.assertIn("[#2]", att)
        self.assertIn("is a revert that doesn't say what it undoes", att)
        self.assertEqual(att.count("doesn't say what it undoes"), 1)   # #3 is not merged: another sentence
        # a revert that pairs is not flagged, a feature that merely has no revert in its title is not either
        _, md, _ = report({1: pr(1, title="feat: pay"), 2: pr(2, title="Revert \"feat: pay\"", comments=())})
        self.assertNotIn("doesn't say", md)

    def test_type_mapping(self):
        prs = {1: pr(1, title="feat: add thing", body="Closes #10"), 2: pr(2, title="fix: stop crash"),
               3: pr(3, title="sec: bump images with fixable CVEs"), 4: pr(4, title="perf: faster list"),
               5: pr(5, title="Add something", ref="work/odd-branch"), 6: pr(6, title="docs: words"),
               7: pr(7, title="security(deps): bump x")}
        facts, md, _ = report(prs, {10: {"parent": "Parent"}})
        self.assertEqual([f["kind"] for f in facts], ["feature", "fix", "security", "other", "other", "chore", "security"])
        users = section(md, "What changes for users")
        self.assertIn("**Security fixes**\n\n- Bump images with fixable CVEs ([#3]", users)
        self.assertIn("[#7]", users.split("**Security fixes**")[1].split("**Other changes**")[0])
        self.assertIn("**Other changes**", users)
        other = users.split("**Other changes**")[1]
        self.assertIn("Faster list", other)
        self.assertIn("Add something", other)
        self.assertNotIn("Faster list", users.split("**Security fixes**")[0])
        self.assertNotIn("Words", users.split("Behind the scenes")[0])
        self.assertIn("· 6 for users ·", md.splitlines()[0])
        self.assertIn("2 security fixes, 2 other", section(md, "Effort"))

    def test_undone_features_leave_the_user_list_and_count(self):
        prs = {1: pr(1, title="feat: tried it", body="Closes #10"), 2: pr(2, title="Revert \"feat: tried it\"", comments=()),
               3: pr(3, title="feat: kept it", body="Closes #10")}
        facts, md, _ = report(prs, {10: {"parent": "P"}})
        self.assertIn("1 for users", md.splitlines()[0])
        users = section(md, "What changes for users")
        self.assertIn("Kept it", users)
        self.assertNotIn("Tried it", users)
        self.assertNotIn("Revert", users)
        self.assertEqual(section(md, "Effort").count("tried and undone in this release"), 1)
        self.assertIn("1 features", section(md, "Effort"))

    def test_legend_and_single_token_fetch(self):
        _, md, _ = report({1: pr(1)})
        q = section(md, "Quality evidence")
        self.assertIn("merge gate", q.split("\n\n")[-1].lower())
        self.assertIn("Mutation", q)
        self.assertIn("waiver", q)
        import botvaerk_release.__main__ as m
        calls = []
        m.login_token = lambda: calls.append(1) or "t"
        m.gather = lambda *a, **k: []
        m.render = lambda *a, **k: ""
        m.main(["report", "--repo", "o/r", "--prs", "1"])
        self.assertEqual(len(calls), 1)

    def test_headline(self):
        runs = [run("tests", "failure"), run("security"), run("merge-gate")]
        prs = {1: pr(1), 2: pr(2, title="fix: x", comments=(), runs=runs), 3: pr(3, title="chore: c"),
               4: pr(4, title="Sync main into next", comments=(), ref="main")}
        _, md, _ = report(prs)
        self.assertEqual(md.splitlines()[0], "**4 changes · 2 for users · QA: 2/3 passed · checks: 1 not green**")
        for runs in ([run("tests"), run("security")], [run("tests"), run("security"), run("merge-gate", status="in_progress", conclusion=None)]):
            _, md, _ = report({1: pr(1, runs=runs)})
            self.assertIn("checks: 1 not green", md.splitlines()[0])
        _, md, _ = report({1: pr(1)})
        self.assertIn("checks: all green", md.splitlines()[0])

    def test_default_waivers_are_explicit_only(self):
        self.assertEqual(rr.load_config()["waiver_texts"], [])
        _, md, _ = report({1: pr(1, body="Risk register: unchanged because small.")})
        self.assertIn("Nothing needs your attention", md)
        self.assertNotIn("used a waiver", md)

    def test_accepted_risks_file_and_custom_text(self):
        p = pr(1, files=("docs/accepted-risks.md",))
        _, md, _ = report({1: p}, accepted_risk_files=["docs/accepted-risks.md"])
        self.assertIn("adds to docs/accepted-risks.md", section(md, "Needs your attention"))
        _, md, _ = report({1: pr(1, files=("docs/other.md",))}, accepted_risk_files=["docs/accepted-risks.md"])
        self.assertNotIn("used a waiver", md)
        _, md, _ = report({1: pr(1, body="we ACCEPT this")}, waiver_texts=["accept this"])
        self.assertIn('text "accept this"', section(md, "Needs your attention"))

    def test_tried_and_undone_in_one_release(self):
        prs = {1: pr(1, title="chore: throwaway", labels=("merge:reverted",)),
               2: pr(2, title="Revert throwaway", body="Reverts #1", comments=()),
               3: pr(3, title="chore: other throwaway", labels=("merge:reverted",))}
        _, md, _ = report(prs)
        att = section(md, "Needs your attention")
        self.assertNotIn("#1]", att)
        self.assertIn("#3]", att)   # its revert is not in this release
        self.assertIn("was tried and undone in this release (reverted by [#2]", section(md, "Effort"))
        self.assertNotIn("#1]", section(md, "After deploy, watch"))
        self.assertIn("#3]", section(md, "After deploy, watch"))

    def test_mutation_score_in_table_and_custom_regex(self):
        facts, md, _ = report({1: pr(1)})
        self.assertEqual(facts[0]["mutation"], 87)
        self.assertIn("✅ 87%", section(md, "Quality evidence"))
        runs = [run("tests"), run("security"), run("merge-gate"), run("mutation", title="killed 91 percent")]
        facts, _, _ = report({1: pr(1, runs=runs)}, mutation_regex=r"killed (\d+) percent")
        self.assertEqual(facts[0]["mutation"], 91)
        facts, _, _ = report({1: pr(1, runs=[run("tests")])})
        self.assertIsNone(facts[0]["mutation"])

    def test_risky_paths_and_effort(self):
        p1, p2 = pr(1, files=("deploy/a.yaml", "app/x.py")), pr(2, merged="2026-01-04T10:00:00Z")
        _, md, _ = report({1: p1, 2: p2})
        w = section(md, "After deploy, watch")
        self.assertIn("`deploy/a.yaml`", w)
        self.assertIn("<details>", w)
        eff = section(md, "Effort")
        self.assertIn("median 1 d 1 h", eff)   # 2 h and 2 d
        self.assertIn("longest 2 d 0 h", eff)
        self.assertIn("2 PRs: 2 features", eff)
        p3 = pr(3, files=tuple(f"deploy/f{i}.yaml" for i in range(9)))
        _, md, _ = report({3: p3})
        w = section(md, "After deploy, watch")
        self.assertEqual(len([l for l in w.splitlines() if l.startswith("- ")]), 1)
        self.assertIn("(9)", w)

    def test_call_count_is_small(self):
        prs = {n: pr(n, body="Closes #10") for n in range(1, 11)}
        _, _, api = report(prs, {10: {"parent": "P"}})
        self.assertEqual(len(api.calls), 10 * 5 + 2)   # 4 per PR + 1 head commit (QA present), 2 once for the shared issue
        self.assertLessEqual(len(api.calls) / 10, 6)

    def test_untrusted_title_is_neutralised(self):
        _, md, _ = report({1: pr(1, title="feat: <script>x</script> @admin | y")})
        self.assertNotIn("<script>", md)
        self.assertNotIn("@admin", md)

    def test_config_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "c.json")
            with open(path, "w") as f:
                json.dump({"release_report": {"risky_paths": ["infra/"]}}, f)
            self.assertEqual(rr.load_config(path)["risky_paths"], ["infra/"])
            for bad in ({"nope": 1}, {"risky_paths": "infra/"}, []):
                with open(path, "w") as f:
                    json.dump({"release_report": bad}, f)
                with self.assertRaises(ValueError):
                    rr.load_config(path)


if __name__ == "__main__":
    unittest.main()
