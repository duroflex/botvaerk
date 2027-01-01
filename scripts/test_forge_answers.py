"""A lookup answered with `{}` stops a bot that deletes or reopens: an error, and no write."""
import contextlib
import io
import unittest
from unittest import mock

import branch_cleanup as bc
import housekeeping as hk
import labels_prune as lp
import stage_bot as sb
from botvaerk_forge import ForgeError, GitHubForge, HttpApi

OLD, REPO, ENV = "2000-01-01T00:00:00Z", {"default_branch": "main"}, {"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t", "DRY_RUN": "false"}
TIP = {"commit": {"sha": "s", "parents": [], "commit": {"message": "m", "committer": {"date": OLD}}}}
RUN = {"id": 1, "status": "action_required", "created_at": OLD, "head_sha": "s", "head_branch": "b",
       "head_repository": {"full_name": "o/r"}, "pull_requests": [{"number": 9}]}

BOTS = [   # (run a bot, the answer to each lookup by the end of its path)
    (lambda f: bc.main({**ENV, "BRANCHES": "x"}, io.StringIO()), {"/o/r": REPO, "/pulls": [], "/branches/x": TIP}),
    (lambda f: bc.main({**ENV, "MERGED": "true"}, io.StringIO()), {"/o/r": REPO, "/pulls": [], "/branches": [{"name": "x"}], "/branches/x": TIP,
                              "main...s": {"ahead_by": 0}}),
    (lambda f: hk.Housekeeping(f, 30, 7, out=io.StringIO(), delay=0).run(),
     {"/pulls": [], "/runs": {"workflow_runs": [RUN]}, "/pulls/9": {"number": 9, "state": "closed"}}),
    (lambda f: lp.main(["--apply"], env=ENV, out=io.StringIO(), forge=f), {"/labels": [{"name": "x"}], "/issues": []}),
    (lambda f: sb.guard_close(f, f.get_issue(1), set(), "deliver"),
     {"/issues/1": {"number": 1, "state": "closed", "labels": []}, "/events": [], "/comments": [], "/timeline": []}),
]


class EmptyAnswers(unittest.TestCase):
    def run_bot(self, run, answers, empty=None):
        api, writes = HttpApi("t", "o/r"), []

        def request(method, path, body=None):
            if method != "GET":
                writes.append((method, path))
                return {}
            key = max((k for k in answers if path.split("?")[0].endswith(k)), key=len, default=None)
            return {} if key in (empty, None) else answers[key]

        api.request = request
        forge = GitHubForge(api=api)
        with mock.patch.object(bc, "open_forge", lambda *a: forge), contextlib.redirect_stdout(io.StringIO()), \
                contextlib.suppress(ForgeError):
            return run(forge), writes
        return "raised", writes

    def test_every_lookup(self):
        for run, answers in BOTS:
            self.assertTrue(self.run_bot(run, answers)[1], "good answers lead to a write")
            for lookup in answers:
                with self.subTest(lookup=lookup, bot=list(answers)):
                    result, writes = self.run_bot(run, answers, lookup)
                    self.assertTrue(result, "no error")
                    self.assertEqual(writes, [])

    def test_cleanup_needs_the_default_branch_name(self):
        with self.assertRaises(ForgeError):
            bc.Cleanup(mock.Mock(repo="o/r", default_branch=lambda: None), False, True)
