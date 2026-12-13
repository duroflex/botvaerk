"""Offline tests of botvaerk_release against a small fake of the GitHub REST API."""
import json
import os
import tempfile
import unittest

import botvaerk_release as rr
from botvaerk_merge_bot import ApiError

HEAD = "a" * 40


def qa(by="Opus 5.5", built="Sonnet 5.5", verdict="PASS", head=HEAD[:7]):
    return f"### QA report\nQA by: QA thread | {by}\nBuilt by: Build thread | {built}\nReviewed head: {head}\n\nVerdict: {verdict}\n"


def run(name, conclusion="success", **kw):
    return {"id": kw.pop("id", 1), "name": name, "status": kw.pop("status", "completed"), "conclusion": conclusion,
            "output": kw}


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
            return [{"parents": [{}] * p, "commit": {"committer": {"date": d}}}
                    for d, p in self.prs[n]["commits"]]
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
        p = pr(1, labels=("next:reverted", "risk:accepted"), body="Risk register: unchanged because small.")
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
               4: pr(4, title="chore: sync main into next (#563)", comments=(), user="github-actions[bot]")}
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
               3: pr(3, title="chore: sync main into next (#5)", comments=(), runs=policy, files=(".github/x.yml",)),
               4: pr(4, title="MERGE COMMIT ONLY: sync main into next", comments=(), runs=red)}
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
        self.assertIn("checks: 2 red", md.splitlines()[0])

    def test_sync_detection_is_strict(self):
        prs = {1: pr(1, title="feat: merge duplicate contacts", comments=()),
               2: pr(2, title="Sync calendar export with school", comments=()),
               3: pr(3, title="feat: x", ref="main", head_repo="fork/r", comments=()),
               4: pr(4, title="feat: y", ref="main", comments=()),
               5: pr(5, title="Chore: Sync main into next (#12)", comments=()),
               6: pr(6, title="sync main into next and more", comments=())}
        facts, md, _ = report(prs)
        self.assertEqual([f["kind"] for f in facts], ["feature", "feature", "feature", "sync", "sync", "feature"])
        att = section(md, "Needs your attention")
        for n in (1, 2, 3, 6):
            self.assertIn(f"#{n}]", att)
        sync_cfg = {"sync_title_regexes": [r"^bot sync$"]}
        facts, _, _ = report({1: pr(1, title="Bot Sync", comments=())}, **sync_cfg)
        self.assertEqual(facts[0]["kind"], "sync")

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
               4: pr(4, title="Revert other change (#2)", comments=()),
               5: pr(5, title="Revert x", body="Reverts #1", comments=(), merged=None)}
        facts, md, _ = report(prs)
        self.assertIn("PR #1 was tried and undone", section(md, "Effort"))
        self.assertIn("PR #2 was tried and undone", section(md, "Effort"))

    def test_legend_and_single_token_fetch(self):
        _, md, _ = report({1: pr(1)})
        q = section(md, "Quality evidence")
        self.assertIn("merge gate", q.split("\n\n")[-1].lower())
        self.assertIn("Mutation", q)
        self.assertIn("waiver", q)
        import botvaerk_release.__main__ as m
        calls = []
        m.token = lambda: calls.append(1) or "t"
        m.gather = lambda *a, **k: []
        m.render = lambda *a, **k: ""
        m.main(["report", "--repo", "o/r", "--prs", "1"])
        self.assertEqual(len(calls), 1)

    def test_headline(self):
        runs = [run("tests", "failure"), run("security"), run("merge-gate")]
        prs = {1: pr(1), 2: pr(2, title="fix: x", comments=(), runs=runs), 3: pr(3, title="chore: c"),
               4: pr(4, title="Sync main into next", comments=())}
        _, md, _ = report(prs)
        self.assertEqual(md.splitlines()[0], "**4 changes · 2 for users · QA: 2/3 passed · checks: 1 red**")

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
        prs = {1: pr(1, title="chore: throwaway", labels=("next:reverted",)),
               2: pr(2, title="Revert throwaway", body="Reverts #1", comments=()),
               3: pr(3, title="chore: other throwaway", labels=("next:reverted",))}
        _, md, _ = report(prs)
        att = section(md, "Needs your attention")
        self.assertNotIn("#1]", att)
        self.assertIn("#3]", att)   # its revert is not in this release
        self.assertIn("PR #1 was tried and undone in this release.", section(md, "Effort"))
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
