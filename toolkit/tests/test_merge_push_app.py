"""Push App token of the merge bot (#341): JWT and token minting (no network), only base writes use it, made_by_bot, loop guard."""
import base64
import json
import os
import re
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from unittest import mock

from botvaerk_merge import __main__ as entry
from botvaerk_forge import app_token as mint
from botvaerk_merge import common, watch

from .test_merge_flow import FakeGh, WatchTest, cfg, run_queue

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")


def make_key(d):
    path = os.path.join(d, "k.pem")
    subprocess.run(["openssl", "genrsa", "-out", path, "2048"], check=True, capture_output=True)
    pub = os.path.join(d, "p.pem")
    subprocess.run(["openssl", "rsa", "-in", path, "-pubout", "-out", pub], check=True, capture_output=True)
    with open(path) as f:
        return f.read(), pub


_PEM_TAG = "PRIVATE " + "KEY"  # built at runtime so secret scanners skip this fake
FAKE_PEM = f"-----BEGIN {_PEM_TAG}-----\nx\n-----END {_PEM_TAG}-----"


def unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class JwtTest(unittest.TestCase):
    def test_jwt_is_rs256_signed_and_short_lived(self):
        with tempfile.TemporaryDirectory() as d:
            key, pub = make_key(d)
            jwt = mint.build_jwt(12345, key, now=1_000_000)
            head, body, sig = jwt.split(".")
            self.assertEqual(json.loads(unb64(head)), {"alg": "RS256", "typ": "JWT"})
            self.assertEqual(json.loads(unb64(body)), {"iat": 999_940, "exp": 1_000_540, "iss": "12345"})
            sigfile, data = os.path.join(d, "s"), os.path.join(d, "d")
            with open(sigfile, "wb") as f:
                f.write(unb64(sig))
            with open(data, "wb") as f:
                f.write(f"{head}.{body}".encode())
            ok = subprocess.run(["openssl", "dgst", "-sha256", "-verify", pub, "-signature", sigfile, data], capture_output=True)
            self.assertEqual(ok.returncode, 0, ok.stderr)

    def test_key_with_literal_backslash_n_is_accepted_and_junk_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            key, _ = make_key(d)
            self.assertTrue(mint.build_jwt(1, key.strip().replace("\n", "\\n"), now=1).count(".") == 2)
        with self.assertRaises(mint.MintError):
            mint.build_jwt(1, "not a key")

    def test_a_bad_key_error_never_contains_the_key(self):
        junk = "-----BEGIN PRIVATE KEY-----\nSECRETSECRET\n-----END PRIVATE KEY-----"
        with self.assertRaises(mint.MintError) as cm:
            mint.build_jwt(1, junk)
        self.assertNotIn("SECRETSECRET", str(cm.exception))


class MintTest(unittest.TestCase):
    def sender(self, calls, installation=None):
        def send(method, path, jwt, body=None):
            calls.append((method, path, jwt, body))
            if method == "GET":
                return installation if installation is not None else {"id": 77}
            return {"token": "ghs_tok", "expires_at": "x"}
        return send

    def test_installation_is_looked_up_and_token_narrowed_to_the_repo(self):
        calls = []
        tok = mint.mint(1, FAKE_PEM, "owner/name", send=self.sender(calls), sign=lambda k, d: b"sig")
        self.assertEqual(tok, "ghs_tok")
        self.assertEqual([c[:2] for c in calls], [("GET", "/repos/owner/name/installation"),
                                                   ("POST", "/app/installations/77/access_tokens")])
        self.assertEqual(calls[1][3], {"repositories": ["name"], "permissions": {"contents": "write", "workflows": "write"}})

    def test_not_installed_is_an_error(self):
        with self.assertRaises(mint.MintError):
            mint.mint(1, FAKE_PEM, "o/r", send=self.sender([], installation={}), sign=lambda k, d: b"s")

    def test_main_masks_the_token_before_anything_else_and_never_prints_the_key(self):
        out, err = StringIO(), StringIO()
        with tempfile.TemporaryDirectory() as d:
            key, _ = make_key(d)
            env = {"PUSH_APP_ID": "9", "PUSH_APP_PRIVATE_KEY": key, "GITHUB_REPOSITORY": "o/r"}
            with redirect_stderr(err):
                self.assertEqual(mint.main(env, out, send=self.sender([])), "ghs_tok")
        self.assertEqual(out.getvalue().strip(), "::add-mask::ghs_tok")
        self.assertNotIn("PRIVATE KEY", out.getvalue() + err.getvalue())
        self.assertNotIn("PUSH_APP_PRIVATE_KEY", env)   # removed from the environment right after reading

    def test_key_is_not_in_the_environment_the_signer_runs_in(self):
        seen = {}
        env = {"PUSH_APP_ID": "9", "PUSH_APP_PRIVATE_KEY": FAKE_PEM, "GITHUB_REPOSITORY": "o/r"}
        with mock.patch.object(mint, "mint", side_effect=lambda *a, **k: seen.update(env=dict(env), key=a[1]) or "t"):
            mint.main(env, StringIO())
        self.assertNotIn("PUSH_APP_PRIVATE_KEY", seen["env"])
        self.assertEqual(seen["key"], FAKE_PEM)

    def test_main_failure_returns_a_non_string(self):
        with redirect_stderr(StringIO()):
            self.assertEqual(mint.main({"PUSH_APP_ID": "", "PUSH_APP_PRIVATE_KEY": "", "GITHUB_REPOSITORY": "o/r"}, StringIO()), 2)


WRITES = ("create_branch", "delete_branch", "move_branch", "create_commit", "create_tree", "merge_branch", "close_pr", "add_comment",
          "add_labels", "remove_label", "dispatch_workflow", "rerun_failed_jobs", "create_issue", "close_issue")


class Tagged:
    """Records which client made a write; delegates to the shared fake forge."""
    def __init__(self, gh, tag, log):
        self.gh, self.tag, self.log = gh, tag, log

    def __getattr__(self, name):
        attr = getattr(self.gh, name)
        if name not in WRITES:
            return attr

        def call(*args, **kw):
            self.log.append((self.tag, name))
            return attr(*args, **kw)
        return call


class OnlyBaseWritesUseTheAppTest(unittest.TestCase):
    def test_queue_lands_with_the_app_token_everything_else_with_the_actions_token(self):
        gh, log = FakeGh(prs=(3,)), []
        c = cfg()
        c["push_forge"] = Tagged(gh, "app", log)
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            from botvaerk_merge import tested_merge
            rows = tested_merge.run(Tagged(gh, "gh", log), c, False)
        self.assertEqual([r["decision"] for r in rows], ["merged"])
        self.assertEqual([e for e in log if e[0] == "app"], [("app", "move_branch")])
        self.assertTrue(any(e == ("gh", "create_branch") for e in log))   # test branch: Actions token

    def test_watch_revert_commit_and_ref_use_the_app_token(self):
        gh, log = WatchTest().red_next(attempt=2), []
        c = cfg()
        c["push_forge"] = Tagged(gh, "app", log)
        with redirect_stdout(StringIO()):
            self.assertEqual(watch.run(Tagged(gh, "gh", log), c, False)["decision"], "revert")
        self.assertEqual([e[1:] for e in log if e[0] == "app"], [("create_commit",), ("move_branch",)])

    def test_without_push_forge_nothing_changes(self):
        gh, log = FakeGh(prs=(3,)), []
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            from botvaerk_merge import tested_merge
            tested_merge.run(Tagged(gh, "gh", log), cfg(), False)
        self.assertFalse([e for e in log if e[0] == "app"])
        self.assertIs(common.pusher("x", {}), "x")


class MainWiringTest(unittest.TestCase):
    BASE = {"GITHUB_TOKEN": "gh", "GITHUB_REPOSITORY": "o/r", "INPUT_BASE": "main", "INPUT_TRUNK": "true"}

    def run_main(self, extra, minted="ghs_tok"):
        seen = {}
        env = {k: v for k, v in {**self.BASE, **extra}.items()}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.dict(entry.ACTIONS, {"queue": lambda api, c, dry: seen.update(cfg=c) or 0}), \
                mock.patch.object(entry, "mint_push_token", return_value=minted), redirect_stderr(StringIO()):
            return entry.main(["queue"]), seen

    def test_opt_in_mints_and_sets_push_forge(self):
        code, seen = self.run_main({"INPUT_PUSH_ENVIRONMENT": "merge-bot", "PUSH_APP_ID": "1", "PUSH_APP_PRIVATE_KEY": "k"})
        self.assertEqual((code, seen["cfg"]["push_forge"].api.token), (0, "ghs_tok"))

    def test_environment_without_secrets_fails_closed(self):
        code, seen = self.run_main({"INPUT_PUSH_ENVIRONMENT": "merge-bot"})
        self.assertEqual((code, seen), (2, {}))

    def test_secrets_without_an_environment_fail_closed_and_never_mint(self):
        with mock.patch.object(entry, "mint_push_token") as minter:
            code, seen = self.run_main({"INPUT_PUSH_ENVIRONMENT": "", "PUSH_APP_ID": "1", "PUSH_APP_PRIVATE_KEY": "k"})
        self.assertEqual((code, seen), (2, {}))
        minter.assert_not_called()

    def test_failed_mint_fails_closed(self):
        code, seen = self.run_main({"INPUT_PUSH_ENVIRONMENT": "e", "PUSH_APP_ID": "1", "PUSH_APP_PRIVATE_KEY": "k"}, minted=2)
        self.assertEqual((code, seen), (2, {}))

    def test_empty_inputs_keep_the_old_behaviour(self):
        code, seen = self.run_main({"INPUT_PUSH_ENVIRONMENT": "", "PUSH_APP_ID": "", "PUSH_APP_PRIVATE_KEY": ""})
        self.assertEqual(code, 0)
        self.assertNotIn("push_forge", seen["cfg"])


class MadeByBotTest(unittest.TestCase):
    def commit(self, login=None, name=None, message="x"):
        return {"author": {"login": login} if login else None, "commit": {"author": {"name": name or ""}, "message": message}}

    def test_actions_bot_and_trailer_as_before(self):
        self.assertTrue(watch.made_by_bot(self.commit("github-actions[bot]")))
        self.assertTrue(watch.made_by_bot(self.commit(message="Merge pull request #3 from o/b\n\nT\n\nMerge-group: 3")))
        self.assertFalse(watch.made_by_bot(self.commit("someone")))

    def test_app_identity_only_when_configured(self):
        app = self.commit("my-merge-app[bot]")
        self.assertFalse(watch.made_by_bot(app))
        self.assertFalse(watch.made_by_bot(app, "other[bot]"))
        self.assertTrue(watch.made_by_bot(app, "My-Merge-App[bot]"))
        self.assertTrue(watch.made_by_bot(self.commit("github-actions[bot]"), "my-merge-app[bot]"))
        self.assertFalse(watch.made_by_bot(self.commit("someone"), "my-merge-app[bot]"))

    def test_bot_login_comes_from_the_input_with_a_default(self):
        self.assertEqual(cfg()["bot_login"], "github-actions[bot]")
        self.assertEqual(cfg(bot_login="my-merge-app[bot]")["bot_login"], "my-merge-app[bot]")

    def test_settled_ignores_a_head_made_by_the_app(self):
        gh = FakeGh(prs=())
        gh.commits = {"h9": {"author": {"login": "my-merge-app[bot]"}, "commit": {"message": "Revert #4", "committer": {"date": "2026-01-01T10:00:00Z"}}}}
        self.assertTrue(watch.settled(gh, cfg(), "h9"))   # old and not recognised: treated as a person's merge
        self.assertFalse(watch.settled(gh, cfg(bot_login="my-merge-app[bot]"), "h9"))


class WorkflowWiringTest(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, ".github", "workflows", "reusable-merge-bot.yml"), encoding="utf-8") as f:
            self.text = f.read()

    def test_inputs_secrets_and_environment_are_declared(self):
        for name in ("push_environment", "bot_login"):
            self.assertRegex(self.text, rf"(?m)^      {name}:\n")
        for name in ("push_app_id", "push_app_private_key"):
            self.assertRegex(self.text, rf"(?m)^      {name}:\n")
        self.assertIn("    environment: ${{ inputs.push_environment }}\n", self.text)
        self.assertIn("PUSH_APP_PRIVATE_KEY: ${{ secrets.push_app_private_key }}", self.text)
        self.assertIn("INPUT_PUSH_ENVIRONMENT: ${{ inputs.push_environment }}", self.text)

    def test_loop_guard_skips_the_apps_own_push_and_workflow_run_events(self):
        m = re.search(r"(?m)^    if: \$\{\{ (.+) \}\}$", self.text)
        self.assertIsNotNone(m)
        guard = m.group(1)
        for needle in ("inputs.push_environment == ''", "github.event_name == 'push'", "github.event_name == 'workflow_run'",
                       "github.actor != inputs.bot_login"):
            self.assertIn(needle, guard)

    def test_no_secret_is_echoed(self):
        self.assertNotRegex(self.text, r"echo .*secrets\.")


if __name__ == "__main__":
    unittest.main()
