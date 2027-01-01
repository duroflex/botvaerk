"""Tests for stage_bot.py. Run: python3 -m unittest discover -s scripts"""
import contextlib
import io
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stage_bot as sb  # noqa: E402
from botvaerk_forge import HttpApi  # noqa: E402
from tests.path_forge import over  # noqa: E402

OWNERS = {"dad"}


def issue(n, labels=(), state="open", reason=None, type_="Task", assignees=("dad",)):
    return {"number": n, "state": state, "state_reason": reason, "type": {"name": type_} if type_ else None,
            "labels": [{"name": l} for l in labels], "assignees": [{"login": a} for a in assignees]}


class Fake:
    repo, base = "duroflex/botvaerk", "https://api.github.com"

    def __init__(self, issues, comments=None, events=None, timeline=None, pulls=None):
        self.timeline = timeline or {}
        self.pulls = pulls or {}
        self.issues = {i["number"]: i for i in issues}
        self.comments = comments or {}
        self.events = events or {}
        self.writes = []
        self.messages = {}  # merge commit sha -> message
        self.edited = None  # PullRequest.lastEditedAt
        self.answer = None  # replaces the whole GraphQL answer; an exception is raised
        self.queries = []

    def graphql(self, query, variables):
        self.queries.append((query, variables))
        if isinstance(self.answer, Exception):
            raise self.answer
        if self.answer is not None:
            return self.answer
        return {"data": {"repository": {"pullRequest": {"lastEditedAt": self.edited}}}}

    def get(self, path):
        if path.startswith("commits/"):
            if path.endswith("/pulls"):
                return getattr(self, "commit_pulls", [])
            return {"commit": {"message": self.messages.get(path.split("/")[1], "Merge pull request #70")}}
        if path == f"{self.base}/repos/{self.repo}":
            return {"default_branch": "main"}
        if path.startswith("pulls/"):
            return self.pulls[int(path.split("/")[1])]
        return self.issues[int(path.split("/")[1])]

    def paginate(self, path):
        n = int(path.split("/")[1])
        if path.endswith("/timeline"):
            return list(self.timeline.get(n, []))
        return list((self.events if path.endswith("/events") else self.comments).get(n, []))

    def post(self, path, data=None):
        self.writes.append(("POST", path, data))
        n = int(path.split("/")[1]) if path.startswith("issues/") else None
        if path.endswith("/comments"):
            self.comments.setdefault(n, []).append({"id": len(self.writes), "body": data["body"], "user": {"login": sb.BOT_LOGIN}})
        if path.endswith("/labels") and n:
            self.issues[n]["labels"] += [{"name": x} for x in data["labels"]]

    def patch(self, path, data=None):
        self.writes.append(("PATCH", path, data))
        if path.startswith("issues/comments/"):
            cid = int(path.split("/")[2])
            for cs in self.comments.values():
                for c in cs:
                    if c["id"] == cid:
                        c["body"] = data["body"]
        elif "state" in data:
            self.issues[int(path.split("/")[1])]["state"] = data["state"]

    def delete(self, path):
        self.writes.append(("DELETE", path))
        n = int(path.split("/")[1])
        name = path.split("/labels/")[1].replace("%3A", ":")
        self.issues[n]["labels"] = [l for l in self.issues[n]["labels"] if l["name"] != name]

    def kinds(self, kind, needle=""):
        return [w for w in self.writes if w[0] == kind and needle in w[1]]


def merged_pr(body, base="main"):
    return {"action": "closed", "pull_request": {"merged": True, "number": 70, "body": body,
                                                  "base": {"ref": base}, "merge_commit_sha": "abc1234def"}}


def gate(verdict, login="qa", frm="Validate", to="Deliver"):
    return {"id": 99, "author_association": "MEMBER", "user": {"login": login}, "body": f"### Gate: {frm} → {to}  (#1)\nVerdict: {verdict}\n"}


class MergedPr(unittest.TestCase):
    def test_moves_to_validate_with_stub_once(self):
        f = Fake([issue(5, ["stage:build", "area:x"])])
        sb.handle(over(f), "pull_request", merged_pr("Closes #5"), OWNERS, "deliver", "main")
        names = [l["name"] for l in f.issues[5]["labels"]]
        self.assertIn("stage:validate", names)
        self.assertNotIn("stage:build", names)
        stubs = [c for c in f.comments[5] if sb.STUB_MARK in c["body"]]
        self.assertEqual(len(stubs), 1)
        self.assertIn("Verdict: PENDING", stubs[0]["body"])
        n_writes = len([w for w in f.writes if w[1].startswith('issues/')])
        sb.handle(over(f), "pull_request", merged_pr("Closes #5"), OWNERS, "deliver", "main")
        self.assertEqual(len([c for c in f.comments[5] if sb.STUB_MARK in c["body"]]), 1)
        self.assertEqual(len(f.kinds("POST", "5/labels")), 1)
        self.assertEqual(len([w for w in f.writes if w[1].startswith('issues/')]), n_writes)

    def test_removes_every_other_stage_label(self):
        f = Fake([issue(5, ["stage:build", "stage:validate", "area:x"])])
        sb.handle(over(f), "pull_request", merged_pr("Closes #5"), OWNERS, "deliver", "main")
        self.assertEqual([l["name"] for l in f.issues[5]["labels"] if l["name"].startswith("stage:")], ["stage:validate"])

    def test_does_not_move_back_from_deliver(self):
        f = Fake([issue(5, ["stage:deliver", "area:x"])])
        sb.handle(over(f), "pull_request", merged_pr("Fixes #5"), OWNERS, "deliver", "main")
        self.assertEqual(f.kinds("POST", "5/labels"), [])
        self.assertEqual(f.comments.get(5, []), [])

    def test_unmerged_or_other_base_ignored(self):
        f = Fake([issue(5, ["stage:build"])])
        ev = merged_pr("Closes #5")
        ev["pull_request"]["merged"] = False
        sb.handle(over(f), "pull_request", ev, OWNERS, "deliver", "main")
        sb.handle(over(f), "pull_request", merged_pr("Closes #5", base="release"), OWNERS, "deliver", "main")
        self.assertEqual(f.writes, [])

    def test_merge_closed_issue_is_reopened_until_gate(self):
        f = Fake([issue(5, ["stage:build", "area:x"], state="closed", reason="completed")])
        sb.handle(over(f), "pull_request", merged_pr("Closes #5"), OWNERS, "deliver", "main")
        self.assertEqual(f.issues[5]["state"], "open")


class PushToDefault(unittest.TestCase):
    """pull_request_target is blocked in public repos (2026-12-02): the stage bot reads the merged PR from the push."""

    def push(self, sha="abc1234def", ref="refs/heads/main"):
        return {"after": sha, "ref": ref, "repository": {"default_branch": "main"}}

    def pr(self, body="Closes #5", base="main", merged=True, sha="abc1234def"):
        return {"number": 70, "body": body, "base": {"ref": base}, "merged_at": "2026-12-10T22:00:00Z" if merged else None,
                "merge_commit_sha": sha}

    def test_push_moves_closed_issue_to_validate(self):
        f = Fake([issue(5, ["stage:build", "area:x"])])
        f.commit_pulls = [self.pr()]
        self.assertEqual(sb.handle(over(f), "push", self.push(), OWNERS, "deliver", "main"), 0)
        self.assertIn("stage:validate", [l["name"] for l in f.issues[5]["labels"]])
        self.assertEqual(len([c for c in f.comments[5] if sb.STUB_MARK in c["body"]]), 1)

    def test_push_to_other_branch_or_unmerged_pr_is_ignored(self):
        f = Fake([issue(5, ["stage:build"])])
        f.commit_pulls = [self.pr()]
        sb.handle(over(f), "push", self.push(ref="refs/heads/batch/x"), OWNERS, "deliver", "main")
        f.commit_pulls = [self.pr(merged=False)]
        sb.handle(over(f), "push", self.push(), OWNERS, "deliver", "main")
        f.commit_pulls = [self.pr(sha="other")]  # a PR merged earlier that merely contains this commit
        sb.handle(over(f), "push", self.push(), OWNERS, "deliver", "main")
        self.assertEqual(f.writes, [])


class CloseGuard(unittest.TestCase):
    def closed(self, f):
        sb.handle(over(f), "issues", {"action": "closed", "issue": {"number": 1}}, OWNERS, "deliver")
        return f.issues[1]["state"]

    def test_reopens_without_gate_once(self):
        f = Fake([issue(1, ["stage:build", "area:x"], state="closed", reason="completed")])
        self.assertEqual(self.closed(f), "open")
        self.assertEqual(len([c for c in f.comments[1] if sb.GUARD_MARK in c["body"]]), 1)
        f.issues[1]["state"] = "closed"
        self.closed(f)
        self.assertEqual(len([c for c in f.comments[1] if sb.GUARD_MARK in c["body"]]), 1)

    def test_stub_is_not_a_gate(self):
        f = Fake([issue(1, ["stage:validate", "area:x"], state="closed", reason="completed")],
                 {1: [{"id": 1, "user": {"login": sb.BOT_LOGIN}, "body": sb.gate_stub(1, 70, "abc1234")}]})
        self.assertEqual(self.closed(f), "open")

    def test_pass_gate_allows_close(self):
        f = Fake([issue(1, ["stage:validate", "area:x"], state="closed", reason="completed")], {1: [gate("PASS")]})
        self.assertEqual(self.closed(f), "closed")

    def test_waived_only_counts_from_owner(self):
        f = Fake([issue(1, ["stage:build", "area:x"], state="closed", reason="completed")], {1: [gate("WAIVED", "qa")]})
        self.assertEqual(self.closed(f), "open")
        f = Fake([issue(1, ["stage:build", "area:x"], state="closed", reason="completed")], {1: [gate("WAIVED", "dad")]})
        self.assertEqual(self.closed(f), "closed")

    def test_waiver_label_only_from_owner(self):
        ev = lambda who: {1: [{"event": "labeled", "label": {"name": "gate:waived"}, "actor": {"login": who}}]}
        f = Fake([issue(1, ["stage:build", "gate:waived", "area:x"], state="closed", reason="completed")], events=ev("bot"))
        self.assertEqual(self.closed(f), "open")
        f = Fake([issue(1, ["stage:build", "gate:waived", "area:x"], state="closed", reason="completed")], events=ev("dad"))
        self.assertEqual(self.closed(f), "closed")

    def test_earlier_gate_does_not_close(self):
        f = Fake([issue(1, ["stage:build", "area:x"], state="closed", reason="completed")],
                 {1: [gate("PASS", "dad", "Ready", "Build")]})
        self.assertEqual(self.closed(f), "open")

    def test_later_fail_cancels_pass(self):
        f = Fake([issue(1, ["stage:validate", "area:x"], state="closed", reason="completed")],
                 {1: [gate("PASS"), gate("FAIL")]})
        self.assertEqual(self.closed(f), "open")

    def test_gate_inside_code_fence_ignored(self):
        fenced = {"id": 3, "user": {"login": "qa"}, "body": "```\n### Gate: Validate → Deliver\nVerdict: PASS\n```"}
        f = Fake([issue(1, ["stage:validate", "area:x"], state="closed", reason="completed")], {1: [fenced]})
        self.assertEqual(self.closed(f), "open")

    def test_waiver_label_removed_or_later_unlabeled(self):
        ev = [{"event": "labeled", "label": {"name": "gate:waived"}, "actor": {"login": "dad"}},
              {"event": "unlabeled", "label": {"name": "gate:waived"}, "actor": {"login": "dad"}}]
        f = Fake([issue(1, ["stage:build", "area:x"], state="closed", reason="completed")], events={1: ev})
        self.assertEqual(self.closed(f), "open")
        f = Fake([issue(1, ["stage:build", "gate:waived", "area:x"], state="closed", reason="completed")], events={1: ev})
        self.assertEqual(self.closed(f), "open")

    def test_merge_race_closed_event_first(self):
        # The issues.closed job runs before the PR job: a merge closed it (commit_id), so it goes to validate, not reopened.
        ev = {1: [{"event": "closed", "commit_id": "abc1234def"}]}
        f = Fake([issue(1, ["stage:build", "area:x"], state="closed", reason="completed")], events=ev)
        sb.handle(over(f), "issues", {"action": "closed", "issue": {"number": 1}}, OWNERS, "validate")
        self.assertEqual(f.issues[1]["state"], "closed")
        self.assertIn("stage:validate", [l["name"] for l in f.issues[1]["labels"]])
        self.assertEqual(len([c for c in f.comments[1] if sb.STUB_MARK in c["body"]]), 1)

    def test_template_verdict_line_is_not_a_pass(self):
        t = gate("PASS | CONCERNS | FAIL | WAIVED")
        f = Fake([issue(1, ["stage:validate", "area:x"], state="closed", reason="completed")], {1: [t]})
        self.assertEqual(self.closed(f), "open")

    def test_outsider_pass_does_not_count(self):
        g = gate("PASS", "mallory")
        g["author_association"] = "NONE"
        f = Fake([issue(1, ["stage:validate", "area:x"], state="closed", reason="completed")], {1: [g]})
        self.assertEqual(self.closed(f), "open")

    def test_bold_verdict_and_concerns_count(self):
        for v in ("**Verdict:** PASS", "Verdict: CONCERNS"):
            g = gate("X")
            g["body"] = f"### Gate: Validate → Deliver  (#1)\n{v}\n"
            f = Fake([issue(1, ["stage:validate", "area:x"], state="closed", reason="completed")], {1: [g]})
            self.assertEqual(self.closed(f), "closed", v)

    def test_owner_login_case_insensitive(self):
        f = Fake([issue(1, ["stage:build", "area:x"], state="closed", reason="completed")], {1: [gate("WAIVED", "Dad")]})
        self.assertEqual(self.closed(f), "closed")

    def test_not_planned_and_deliver_stay_closed(self):
        f = Fake([issue(1, ["stage:build", "area:x"], state="closed", reason="not_planned")])
        self.assertEqual(self.closed(f), "closed")
        f = Fake([issue(1, ["stage:deliver", "area:x"], state="closed", reason="completed")])
        self.assertEqual(self.closed(f), "closed")

    def test_no_stage_label_needs_gate(self):
        f = Fake([issue(1, ["area:x"], state="closed", reason="completed")])
        self.assertEqual(self.closed(f), "open")

    def test_min_stage_validate(self):
        f = Fake([issue(1, ["stage:validate", "area:x"], state="closed", reason="completed")])
        sb.handle(over(f), "issues", {"action": "closed", "issue": {"number": 1}}, OWNERS, "validate")
        self.assertEqual(f.issues[1]["state"], "closed")


class ClosedByMergedPr(unittest.TestCase):
    """#387: the close event often has no commit_id; a merged PR that closes the issue is the proof."""

    MERGED = "2026-12-21T12:00:00Z"

    def fake(self, body="Closes #1", base="main", merged=MERGED, repo="duroflex/botvaerk", stage="stage:build", comments=()):
        src = {"number": 70, "body": body, "repository": {"full_name": repo}, "pull_request": {"merged_at": merged}}
        return Fake([issue(1, [stage, "area:x"], state="closed", reason="completed")], {1: list(comments)},
                    {1: [{"event": "closed", "commit_id": None}]},
                    {1: [{"event": "cross-referenced", "source": {"issue": src}}]},
                    {70: {"number": 70, "body": body, "base": {"ref": base}, "merged_at": merged,
                          "merge_commit_sha": "abc1234def"}})

    def close(self, f, min_stage="validate", default_branch="main"):
        sb.handle(over(f), "issues", {"action": "closed", "issue": {"number": 1}}, OWNERS, min_stage, default_branch)
        return f.issues[1]["state"]

    def fail_gate(self, at):
        return dict(gate("FAIL"), created_at=at)

    def stubs(self, f):
        return [c for c in f.comments[1] if sb.STUB_MARK in c["body"]]

    def test_stays_closed_and_moves_to_validate_with_one_stub(self):
        for word in ("Closes", "Fixes", "Resolves"):
            f = self.fake(body=f"{word} #1")
            self.assertEqual(self.close(f), "closed", word)
            self.assertEqual(self.close(f), "closed", word)
            self.assertIn("stage:validate", [l["name"] for l in f.issues[1]["labels"]])
            self.assertEqual(len(self.stubs(f)), 1)
            self.assertIn("Merged: #70 (abc1234)", self.stubs(f)[0]["body"])

    def test_default_branch_is_fetched_when_the_event_has_none(self):
        self.assertEqual(self.close(self.fake(), default_branch=None), "closed")
        self.assertEqual(self.close(self.fake(base="release"), default_branch=None), "open")

    def test_reopens_without_a_qualifying_pr(self):
        cases = {"unmerged": {"merged": None}, "other branch": {"base": "release"},
                 "other repository": {"repo": "other-owner/other-repo"}, "no keyword": {"body": "See #1"},
                 "other issue": {"body": "Closes #12"}}
        for name, kw in cases.items():
            f = self.fake(**kw)
            self.assertEqual(self.close(f), "open", name)
            self.assertEqual(self.stubs(f), [], name)

    def test_fail_after_merge_reopens(self):
        for stage in ("stage:build", "stage:validate"):
            f = self.fake(stage=stage, comments=[self.fail_gate("2026-12-21T13:00:00Z")])
            self.assertEqual(self.close(f), "open", stage)
            self.assertEqual(len([c for c in f.comments[1] if sb.GUARD_MARK in c["body"]]), 1)

    def test_fail_before_merge_does_not_count(self):
        for stage in ("stage:build", "stage:validate"):
            f = self.fake(stage=stage, comments=[self.fail_gate("2026-12-21T11:00:00Z")])
            self.assertEqual(self.close(f), "closed", stage)

    def test_deliver_minimum_still_needs_a_gate(self):
        f = self.fake()
        self.assertEqual(self.close(f, "deliver"), "open")
        self.assertIn("stage:validate", [l["name"] for l in f.issues[1]["labels"]])
        f = self.fake(comments=[gate("PASS")])
        self.assertEqual(self.close(f, "deliver"), "closed")

    def test_only_a_cross_reference_counts(self):
        for event in ("connected", "referenced", "mentioned"):
            f = self.fake()
            f.timeline[1][0]["event"] = event
            self.assertEqual(self.close(f), "open", event)

    def quiet_close(self, f):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            state = self.close(f)
        return state, out.getvalue()

    def test_body_edited_after_merge_does_not_count(self):
        f = self.fake()
        f.edited = "2026-12-21T12:00:01Z"
        self.assertEqual(self.close(f), "open")
        self.assertEqual(self.stubs(f), [])

    def test_body_edited_up_to_the_merge_counts(self):
        for at in ("2026-12-21T11:00:00Z", self.MERGED):
            f = self.fake()
            f.edited = at
            self.assertEqual(self.close(f), "closed", at)
            self.assertEqual(f.queries[0][1], {"owner": "duroflex", "name": "botvaerk", "number": 70})
            self.assertIn("pullRequest(number: $number) { lastEditedAt }", f.queries[0][0])

    def test_merge_commit_message_counts_when_the_body_does_not(self):
        for name, body, edited in (("edited", "Closes #1", "2026-12-22T00:00:00Z"), ("no keyword", "See #1", None)):
            f = self.fake(body=body)
            f.edited = edited
            f.messages["abc1234def"] = "feat: x\n\nCloses #1"
            self.assertEqual(self.close(f), "closed", name)
            self.assertEqual(len(self.stubs(f)), 1, name)

    def test_graphql_failure_fails_closed(self):
        ok = {"repository": {"pullRequest": {"lastEditedAt": None}}}
        answers = {"raises": OSError("boom"), "errors": {"errors": [{"message": "no"}], "data": ok},
                   "no data": {"data": None}, "no PR": {"data": {"repository": {"pullRequest": None}}},
                   "no field": {"data": {"repository": {"pullRequest": {}}}}, "empty": {}}
        for name, answer in answers.items():
            f = self.fake()
            f.answer = answer
            state, out = self.quiet_close(f)
            self.assertEqual(state, "open", name)
            self.assertIn("::warning::", out, name)
            f = self.fake()
            f.answer = answer
            f.messages["abc1234def"] = "Fixes #1"
            self.assertEqual(self.quiet_close(f)[0], "closed", name)

    def test_graphql_is_sent_even_in_dry_run(self):
        calls = []
        def opened(req, timeout=None):
            calls.append((req.get_method(), req.full_url))
            answer = mock.MagicMock()
            answer.__enter__.return_value.read.return_value = b'{"data": 1}'
            return answer
        api = HttpApi("t", "o/r", dry_run=True, preview=True)
        with mock.patch("urllib.request.build_opener", lambda *a: mock.Mock(open=opened)):
            self.assertEqual(api.request("POST", "/graphql", {"query": "query q"}), {"data": 1})
            with contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertIsNone(api.request("POST", "/graphql", {"query": "mutation m"}))
        self.assertEqual(calls, [("POST", "https://api.github.com/graphql")])
        self.assertIn('DRY-RUN POST graphql {"query": "mutation m"}', err.getvalue())


class Trust(unittest.TestCase):
    def test_marker_pasted_by_user_is_ignored(self):
        forged = {"id": 50, "user": {"login": "mallory"}, "body": sb.STUB_MARK + " and " + sb.META_MARK}
        f = Fake([issue(5, ["stage:build"], type_=None)], {5: [forged]})
        sb.handle(over(f), "pull_request", merged_pr("Closes #5"), OWNERS, "validate", "main")
        self.assertEqual(len([c for c in f.comments[5] if c["user"]["login"] == sb.BOT_LOGIN and sb.STUB_MARK in c["body"]]), 1)
        self.assertEqual(forged["body"], sb.STUB_MARK + " and " + sb.META_MARK)

    def test_one_bad_issue_does_not_stop_the_others(self):
        f = Fake([issue(7, ["stage:build", "area:x"])])  # #1 does not exist -> KeyError
        failed = sb.handle(over(f), "pull_request", merged_pr("Closes #1\nCloses #7"), OWNERS, "deliver", "main")
        self.assertEqual(failed, 1)
        self.assertIn("stage:validate", [l["name"] for l in f.issues[7]["labels"]])

    def test_issues_event_without_issue_is_ignored(self):
        self.assertEqual(sb.handle(over(Fake([])), "issues", {"action": "closed"}, OWNERS, "deliver"), 0)


class Metadata(unittest.TestCase):
    def test_missing_all(self):
        f = Fake([issue(1, [], type_=None, assignees=())])
        sb.handle(over(f), "issues", {"action": "opened", "issue": {"number": 1}}, OWNERS, "deliver")
        body = f.comments[1][0]["body"]
        for word in ("Type", "assignee"):
            self.assertIn(word, body)
        self.assertNotIn("area:", body)

    def test_complete_issue_no_comment(self):
        f = Fake([issue(1, [])])  # no area: label needed
        sb.handle(over(f), "issues", {"action": "opened", "issue": {"number": 1}}, OWNERS, "deliver")
        self.assertEqual(f.writes, [])

    def test_comment_says_resolved_when_complete(self):
        f = Fake([issue(1, [], type_=None, assignees=())])
        ev = {"action": "opened", "issue": {"number": 1}}
        sb.handle(over(f), "issues", ev, OWNERS, "deliver")
        f.issues[1].update(type={"name": "Task"}, assignees=[{"login": "dad"}], labels=[{"name": "area:x"}])
        sb.handle(over(f), "issues", ev, OWNERS, "deliver")
        self.assertEqual(len(f.comments[1]), 1)
        self.assertIn("both set", f.comments[1][0]["body"])

    def test_comment_updated_in_place_not_duplicated(self):
        f = Fake([issue(1, [], type_=None, assignees=())])
        ev = {"action": "opened", "issue": {"number": 1}}
        sb.handle(over(f), "issues", ev, OWNERS, "deliver")
        sb.handle(over(f), "issues", ev, OWNERS, "deliver")
        self.assertEqual(len(f.comments[1]), 1)
        f.issues[1]["assignees"] = [{"login": "dad"}]
        sb.handle(over(f), "issues", ev, OWNERS, "deliver")
        self.assertEqual(len(f.comments[1]), 1)
        self.assertNotIn("assignee", f.comments[1][0]["body"])


class Parse(unittest.TestCase):
    def test_closed_issues(self):
        self.assertEqual(sb.closed_issues("Closes #3, fixes #4 and resolved #3. See #9"), [3, 4])

    def test_highest_stage_wins(self):
        self.assertEqual(sb.stage_of(issue(1, ["stage:build", "stage:validate"])), "validate")


if __name__ == "__main__":
    unittest.main()
