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
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(json.dumps(args) + "\\n")
path = args[1]
answers = json.loads(os.environ["FAKE_ANSWERS"])
rc, out, err = answers.get(path, [1, '{"message":"Not Found"}', "gh: Not Found (HTTP 404)"]) if "-f" not in args else answers.get("create", [0, "{}", ""])
sys.stdout.write(out)
sys.stderr.write(err)
sys.exit(rc)
'''
REF = "repos/o/r/git/ref/tags/toolkit-v1.2.3"
NOT_FOUND = [1, '{"message":"Not Found","status":"404"}', "gh: Not Found (HTTP 404)"]


def found(sha, kind="commit"):
    return [0, json.dumps({"object": {"type": kind, "sha": sha}}), ""]


class ToolkitTag(unittest.TestCase):
    def go(self, answers, version="1.2.3\n", sha=SHA):
        with tempfile.TemporaryDirectory() as d:
            gh = os.path.join(d, "gh")
            with open(gh, "w") as f:
                f.write(FAKE_GH)
            os.chmod(gh, os.stat(gh).st_mode | stat.S_IEXEC)
            vf = os.path.join(d, "VERSION")
            with open(vf, "w") as f:
                f.write(version)
            env = dict(os.environ, FAKE_LOG=os.path.join(d, "log"), FAKE_ANSWERS=json.dumps(answers))
            r = subprocess.run([sys.executable, os.path.join(HERE, "toolkit_tag.py"), "--repo", "o/r", "--version-file", vf,
                                "--sha", sha, "--gh", gh], capture_output=True, text=True, env=env)
            log = []
            if os.path.exists(env["FAKE_LOG"]):
                with open(env["FAKE_LOG"]) as f:
                    log = [json.loads(l) for l in f]
            return r.returncode, r.stdout, [c for c in log if "-f" in c]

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


if __name__ == "__main__":
    unittest.main()
