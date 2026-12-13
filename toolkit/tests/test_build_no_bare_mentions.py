import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.build_no_bare_mentions import NoBareMentions
from botvaerk_checks.context.fixture import FixtureContext


def run(body, comments=()):
    return NoBareMentions().run(FixtureContext({"pr": {"body": body}, "comments": list(comments)}))


class NoBareMentionsTest(unittest.TestCase):
    def test_pass_wrapped_and_ignored(self):
        body = ("Use `@types/node` \n```\n@fenced\n```\nmail a@b.com, x@y, <!-- @hidden -->\n"
                "Co-Authored-By: Claude @bot\n_Requested by @dad_\n")
        self.assertEqual(run(body).status, Status.PASS)

    def test_fail_bare_mention(self):
        r = run("thanks @octocat for the review")
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("`@octocat`", r.findings[0])

    def test_fail_bot_comment_only(self):
        c = [{"user": "github-actions[bot]", "body": "ping @someone"}, {"user": "human", "body": "@ok"}]
        r = run("fine", c)
        self.assertEqual(r.status, Status.FAIL)
        self.assertEqual(len(r.findings), 1)

    def test_skip_no_pr(self):
        r = NoBareMentions().run(FixtureContext())
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0])
