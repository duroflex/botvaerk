"""Tests for toolkit_tag.py with a fake `gh`. Run: python3 -m unittest discover -s scripts"""
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SHA = "a" * 40
OTHER = "b" * 40
FAKE_GH = '''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
entry = args + [sys.stdin.read()] if "--input" in args else args
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(json.dumps(entry) + "\\n")
path = [a for a in args[1:] if a != "-i"][0]
answers = json.loads(os.environ["FAKE_ANSWERS"])
state = os.environ["FAKE_LOG"] + ".created"
if "-f" in args or "--input" in args:
    key = "create-i:" + path if "-i" in args else "create:" + path
    if "sha=" + "e" * 40 in args:
        key = "create-annotated-ref"
    rc, out, err = answers.get(key, answers.get("create:" + path, answers.get("create", [0, "{}", ""])))
    if rc == 0:
        open(state, "w").close()
else:
    default = [1, '{"message":"Not Found"}', "gh: Not Found (HTTP 404)"]
    rc, out, err = answers.get("after:" + path, answers.get(path, default)) if os.path.exists(state) else answers.get(path, default)
sys.stdout.write(out)
sys.stderr.write(err)
sys.exit(rc)
'''
REF = "repos/o/r/git/ref/tags/toolkit-v1.2.3"
NOT_FOUND = [1, '{"message":"Not Found","status":"404"}', "gh: Not Found (HTTP 404)"]


def found(sha, kind="commit"):
    return [0, json.dumps({"object": {"type": kind, "sha": sha}}), ""]


class ToolkitTag(unittest.TestCase):
    def go(self, answers, version="1.2.3\n", sha=SHA, extra_env=None):
        with tempfile.TemporaryDirectory() as d:
            gh = os.path.join(d, "gh")
            with open(gh, "w") as f:
                f.write(FAKE_GH)
            os.chmod(gh, os.stat(gh).st_mode | stat.S_IEXEC)
            vf = os.path.join(d, "VERSION")
            with open(vf, "w") as f:
                f.write(version)
            env = dict(os.environ, FAKE_LOG=os.path.join(d, "log"), FAKE_ANSWERS=json.dumps(answers),
                       GITHUB_STEP_SUMMARY=os.path.join(d, "summary"), **(extra_env or {}))
            r = subprocess.run([sys.executable, os.path.join(HERE, "toolkit_tag.py"), "--repo", "o/r", "--version-file", vf,
                                "--sha", sha, "--gh", gh], capture_output=True, text=True, env=env)
            log = []
            if os.path.exists(env["FAKE_LOG"]):
                with open(env["FAKE_LOG"]) as f:
                    log = [json.loads(l) for l in f]
            self.summary = open(env["GITHUB_STEP_SUMMARY"]).read() if os.path.exists(env["GITHUB_STEP_SUMMARY"]) else ""
            return r.returncode, r.stdout, [c for c in log if "-f" in c or "--input" in c]

    def test_missing_tag_404_body_on_stdout_creates(self):
        rc, out, creates = self.go({REF: NOT_FOUND})
        self.assertEqual(rc, 0, out)
        self.assertIn("Created toolkit-v1.2.3", out)
        self.assertEqual(len(creates), 1)
        self.assertIn(f"sha={SHA}", creates[0])
        self.assertIn("ref=refs/tags/toolkit-v1.2.3", creates[0])

    def test_same_sha_is_noop(self):
        rc, out, creates = self.go({REF: found(SHA)})
        self.assertEqual(rc, 0)
        self.assertIn("nothing to do", out)
        self.assertEqual(creates, [])

    def test_other_sha_fails_and_never_moves(self):
        rc, out, creates = self.go({REF: found(OTHER)})
        self.assertEqual(rc, 1)
        self.assertIn("never moved", out)
        self.assertEqual(creates, [])

    def test_non_404_error_fails_without_creating(self):
        rc, out, creates = self.go({REF: [1, '{"message":"Server Error"}', "gh: Server Error (HTTP 500)"]})
        self.assertEqual(rc, 1)
        self.assertEqual(creates, [])

    def test_bad_version_fails(self):
        for v in ("1.2", "v1.2.3", "1.2.3-rc1", ""):
            rc, out, creates = self.go({REF: NOT_FOUND}, version=v)
            self.assertEqual(rc, 1, v)
            self.assertEqual(creates, [])

    def test_bad_sha_fails(self):
        rc, out, creates = self.go({REF: NOT_FOUND}, sha="HEAD")
        self.assertEqual(rc, 1)
        self.assertEqual(creates, [])

    def test_annotated_tag_same_commit_is_noop(self):
        tagobj = "c" * 40
        answers = {REF: found(tagobj, "tag"), f"repos/o/r/git/tags/{tagobj}": found(SHA)}
        rc, out, creates = self.go(answers)
        self.assertEqual(rc, 0, out)
        self.assertEqual(creates, [])

    def test_annotated_tag_other_commit_fails(self):
        tagobj = "c" * 40
        answers = {REF: found(tagobj, "tag"), f"repos/o/r/git/tags/{tagobj}": found(OTHER)}
        rc, out, creates = self.go(answers)
        self.assertEqual(rc, 1)
        self.assertEqual(creates, [])

    def test_non_commit_object_fails(self):
        rc, out, creates = self.go({REF: found("d" * 40, "tree")})
        self.assertEqual(rc, 1)
        self.assertEqual(creates, [])

    def test_create_failure_fails(self):
        rc, out, creates = self.go({REF: NOT_FOUND, "create": [1, "{}", "gh: Forbidden (HTTP 403)"]})
        self.assertEqual(rc, 1)

    HEADERS = ("HTTP/2.0 403 Forbidden\nX-Accepted-Github-Permissions: contents=write\nX-Github-Request-Id: ABCD:1234\n"
               "X-Ratelimit-Resource: core\n\n")
    CREATE = "create:repos/o/r/git/refs"
    DENIED = [1, '{"message":"Resource not accessible by integration"}', "gh: Resource not accessible by integration (HTTP 403)"]

    def denied_refs(self, token="s3cr3t-token-value"):
        return {REF: NOT_FOUND, self.CREATE: self.DENIED,
                "create-i:repos/o/r/git/refs": [1, self.HEADERS + '{"message":"Resource not accessible by integration","echo":"' + token + '"}', ""]}

    def test_403_prints_evidence_then_release_fallback_works(self):
        answers = self.denied_refs()
        answers["create:repos/o/r/git/tags"] = [1, "{}", "gh: Forbidden (HTTP 403)"]
        answers["create:repos/o/r/releases"] = [0, "{}", ""]
        answers["after:" + REF] = found(SHA)
        rc, out, creates = self.go(answers)
        self.assertEqual(rc, 0, out)
        self.assertIn("status line: HTTP/2.0 403 Forbidden", out)
        self.assertIn("x-accepted-github-permissions: contents=write", out)
        self.assertIn("x-github-request-id: ABCD:1234", out)
        self.assertIn("x-ratelimit-resource: core", out)
        release = [c for c in creates if "repos/o/r/releases" in c]
        self.assertEqual(len(release), 1)
        body = json.loads(release[0][-1])
        self.assertEqual((body["tag_name"], body["target_commitish"], body["prerelease"], body["draft"], body["name"]),
                         ("toolkit-v1.2.3", SHA, True, False, "toolkit v1.2.3"))
        self.assertIn("pre-release (releases)", self.summary)

    def test_fallback_tag_at_wrong_commit_fails_and_deletes_nothing(self):
        answers = self.denied_refs()
        answers["create:repos/o/r/git/tags"] = [1, "{}", "gh: Forbidden (HTTP 403)"]
        answers["after:" + REF] = found(OTHER)
        rc, out, creates = self.go(answers)
        self.assertEqual(rc, 1)
        self.assertIn(f"expected {SHA}", out)
        self.assertIn("Nothing was deleted", out)

    def test_all_fail_exit_1_with_evidence(self):
        answers = self.denied_refs()
        answers["create:repos/o/r/git/tags"] = [1, "{}", "gh: Forbidden (HTTP 403)"]
        answers["create:repos/o/r/releases"] = [1, "{}", "gh: Forbidden (HTTP 403)"]
        rc, out, creates = self.go(answers)
        self.assertEqual(rc, 1)
        self.assertIn("could not create toolkit-v1.2.3 by any method", out)
        self.assertIn("HTTP/2.0 403 Forbidden", out)
        self.assertIn("FAILED", self.summary)

    def test_annotated_fallback_creates_ref_to_tag_object(self):
        answers = self.denied_refs()
        answers["create:repos/o/r/git/tags"] = [0, json.dumps({"sha": "e" * 40}), ""]
        answers["create-annotated-ref"] = [0, "{}", ""]
        answers["after:" + REF] = found("e" * 40, "tag")
        answers["repos/o/r/git/tags/" + "e" * 40] = found(SHA)
        rc, out, creates = self.go(answers)
        tagcall = [c for c in creates if "repos/o/r/git/tags" in c][0]
        self.assertEqual(json.loads(tagcall[-1]), {"tag": "toolkit-v1.2.3", "message": "toolkit-v1.2.3", "object": SHA, "type": "commit"})
        refcalls = [c for c in creates if "repos/o/r/git/refs" in c and "sha=" + "e" * 40 in c]
        self.assertEqual(len(refcalls), 1)
        self.assertEqual([c for c in creates if "repos/o/r/releases" in c], [])
        self.assertEqual(rc, 0, out)

    def test_evidence_never_prints_token(self):
        token = "s3cr3t-token-value"
        answers = self.denied_refs(token)
        answers["create:repos/o/r/git/tags"] = [1, token, "gh: " + token]
        answers["create:repos/o/r/releases"] = [1, token, "gh: " + token]
        rc, out, creates = self.go(answers, extra_env={"GH_TOKEN": token})
        self.assertEqual(rc, 1)
        self.assertNotIn(token, out)
        self.assertNotIn(token, self.summary)
        self.assertIn("***", out)


if __name__ == "__main__":
    unittest.main()
