"""Tests for the scripts in this folder. Run: python3 -m unittest discover -s scripts"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


def run(script, *args, env=None):
    e = dict(os.environ)
    e.update(env or {})
    r = subprocess.run([sys.executable, os.path.join(HERE, script), *args], capture_output=True, text=True, env=e)
    return r.returncode, r.stdout


def write(root, rel, text, mode=None):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(text)
    if mode:
        os.chmod(p, mode)


class PluginDir(unittest.TestCase):
    def check(self, files):
        with tempfile.TemporaryDirectory() as d:
            for rel, text in files.items():
                write(d, rel, text)
            return run("check_plugin_dir.py", d)

    def test_clean(self):
        rc, _ = self.check({"skills/a/SKILL.md": "# A\n```\nPR --> main\n```\n```markdown\n# ADR\n```\n"})
        self.assertEqual(rc, 0)

    def test_script_file(self):
        self.assertEqual(self.check({"x/run.sh": "echo hi\n"})[0], 1)

    def test_shebang(self):
        self.assertEqual(self.check({"x/tool": "#!/bin/sh\n"})[0], 1)

    def test_build_file(self):
        self.assertEqual(self.check({"Makefile": "all:\n"})[0], 1)

    def test_hooks_folder(self):
        self.assertEqual(self.check({"hooks/hooks.json": "{}"})[0], 1)

    def test_bash_block(self):
        self.assertEqual(self.check({"a.md": "```bash\nls\n```\n"})[0], 1)

    def test_untagged_command_block(self):
        self.assertEqual(self.check({"a.md": "```\n$ git push\n```\n"})[0], 1)
        self.assertEqual(self.check({"a.md": "```\ngh pr list\n```\n"})[0], 1)

    def test_executable_bit(self):
        with tempfile.TemporaryDirectory() as d:
            write(d, "a.md", "hi\n", 0o755)
            self.assertEqual(run("check_plugin_dir.py", d)[0], 1)

    def test_real_plugin_is_clean(self):
        root = os.path.dirname(HERE)
        self.assertEqual(run("check_plugin_dir.py", os.path.join(root, "plugins", "botvaerk"))[0], 0)


EVIDENCE = "\n## How it was verified\n```\n12 passed\n```\n"


class PrBody(unittest.TestCase):
    def rc(self, ref, body):
        return run("check_pr_body.py", env={"HEAD_REF": ref, "PR_BODY": body})[0]

    def test_ok(self):
        self.assertEqual(self.rc("claude/feat-42-x", "Closes #42" + EVIDENCE), 0)

    def test_no_closes(self):
        self.assertEqual(self.rc("claude/feat-42-x", "text" + EVIDENCE), 1)

    def test_wrong_closes(self):
        self.assertEqual(self.rc("claude/feat-42-x", "Closes #43" + EVIDENCE), 1)

    def test_two_closes(self):
        self.assertEqual(self.rc("claude/feat-42-x", "Closes #42, closes #43" + EVIDENCE), 1)

    def test_no_evidence(self):
        self.assertEqual(self.rc("claude/feat-42-x", "Closes #42"), 1)

    def test_empty_evidence_section(self):
        self.assertEqual(self.rc("claude/feat-42-x", "Closes #42\n## How it was verified\n```\n```\n## Other\nx"), 1)

    def test_no_issue_branch(self):
        self.assertEqual(self.rc("claude/chore-deps", "x" + EVIDENCE), 0)

    def test_dependabot(self):
        self.assertEqual(self.rc("dependabot/pip/x", ""), 0)


class Versions(unittest.TestCase):
    def rc(self, version, changelog):
        with tempfile.TemporaryDirectory() as d:
            write(d, "p.json", json.dumps({"version": version}))
            write(d, "c.md", changelog)
            return run("check_versions.py", os.path.join(d, "p.json"), os.path.join(d, "c.md"))[0]

    def test_match(self):
        self.assertEqual(self.rc("0.2.0", "# Changelog\n\n## Unreleased\n- x\n\n## 0.2.0\n- y\n"), 0)

    def test_mismatch(self):
        self.assertEqual(self.rc("0.1.0", "# Changelog\n\n## 0.2.0\n"), 1)

    def test_no_heading(self):
        self.assertEqual(self.rc("0.1.0", "# Changelog\n"), 1)

    def test_repo_is_consistent(self):
        root = os.path.dirname(HERE)
        self.assertEqual(run("check_versions.py", os.path.join(root, "plugins/botvaerk/.claude-plugin/plugin.json"),
                             os.path.join(root, "CHANGELOG.md"))[0], 0)


if __name__ == "__main__":
    unittest.main()
