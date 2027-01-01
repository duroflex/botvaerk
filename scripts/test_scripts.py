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


class Versions(unittest.TestCase):
    FILES = {"plugins/botvaerk/.claude-plugin/plugin.json": '{"name": "a", "version": "%s"}',
             "plugins/botvaerk-guard/.claude-plugin/plugin.json": '{"version": "%s"}',
             "toolkit/VERSION": "%s\n", ".claude-plugin/marketplace.json": '{"metadata": {"version": "%s"}}'}

    def project(self, d, changelog="# C\n\n<!-- note -->\n\n## Unreleased\n- x\n\n## 1.2.0\n- y\n", **other):
        write(d, "CHANGELOG.md", changelog)
        for rel, text in self.FILES.items():
            write(d, rel, text % other.get(rel.split("/")[-1].replace(".", "_"), "1.2.0"))

    def test_all_the_same(self):
        with tempfile.TemporaryDirectory() as d:
            self.project(d)
            self.assertEqual(run("check_versions.py", d)[0], 0)

    def test_any_one_differs_and_write_repairs_it(self):
        for name in ("plugin_json", "VERSION", "marketplace_json"):
            with self.subTest(name), tempfile.TemporaryDirectory() as d:
                self.project(d, **{name: "1.1.0"})
                rc, out = run("check_versions.py", d)
                self.assertEqual(rc, 1)
                self.assertIn("says 1.1.0", out)
                self.assertEqual(run("check_versions.py", "--write", d)[0], 0)
                self.assertEqual(run("check_versions.py", d)[0], 0)

    def test_below_one_only_the_plugin_has_to_match(self):
        old = "# C\n\n## 0.2.0\n- y\n"
        with tempfile.TemporaryDirectory() as d:
            self.project(d, changelog=old, plugin_json="0.2.0", VERSION="0.1.0", marketplace_json="0.1.0")
            write(d, "plugins/botvaerk-guard/.claude-plugin/plugin.json", '{"version": "0.1.0"}')
            self.assertEqual(run("check_versions.py", d)[0], 0)
            self.assertEqual(run("check_versions.py", "--write", d)[0], 0)
            with open(os.path.join(d, "toolkit/VERSION")) as f:
                self.assertEqual(f.read(), "0.2.0\n")
            write(d, "plugins/botvaerk/.claude-plugin/plugin.json", '{"version": "0.1.0"}')
            self.assertEqual(run("check_versions.py", d)[0], 1)

    def test_missing_file_and_no_heading(self):
        with tempfile.TemporaryDirectory() as d:
            self.project(d)
            os.remove(os.path.join(d, "toolkit/VERSION"))
            self.assertEqual(run("check_versions.py", d)[0], 1)
        with tempfile.TemporaryDirectory() as d:
            self.project(d, changelog="# C\n")
            self.assertEqual(run("check_versions.py", d)[0], 1)

    def test_repo_is_consistent(self):
        self.assertEqual(run("check_versions.py", os.path.dirname(HERE))[0], 0)


class Fragments(unittest.TestCase):
    def check(self, files, head_ref="", changed="", labels=""):
        with tempfile.TemporaryDirectory() as d:
            for rel, text in files.items():
                write(d, rel, text)
            return run("check_fragments.py", env={"FRAGMENTS_DIR": os.path.join(d, "changelog.d"), "HEAD_REF": head_ref,
                                                  "PR_LABELS": labels, "CHANGED_FILES": changed})[0]

    def test_clean(self):
        self.assertEqual(self.check({"changelog.d/49-x.md": "- a\n", "changelog.d/README.md": ""}), 0)

    def test_bad_name(self):
        self.assertEqual(self.check({"changelog.d/Foo.md": "- a\n"}), 1)
        self.assertEqual(self.check({"changelog.d/legacy-1-a.md": "- a\n"}), 0)

    def test_empty(self):
        self.assertEqual(self.check({"changelog.d/49-x.md": "  \n"}), 1)

    def test_pr_needs_fragment(self):
        self.assertEqual(self.check({}, "claude/feat-49-x", "scripts/a.py"), 1)
        self.assertEqual(self.check({}, "claude/feat-49-x", "changelog.d/49-x.md"), 0)
        self.assertEqual(self.check({}, "claude/feat-49-x", "changelog.d/4-x.md"), 1)

    def test_exemptions(self):
        self.assertEqual(self.check({}, "claude/docs-49-x", "docs/a.md"), 0)
        self.assertEqual(self.check({}, "claude/feat-49-x", "docs/a.md", labels="no-changelog"), 0)
        self.assertEqual(self.check({}, "claude/chore-tidy", "a"), 0)
        self.assertEqual(self.check({}, "dependabot/pip/x", "a"), 0)

    def test_changelog_edit(self):
        self.assertEqual(self.check({}, "claude/feat-49-x", "CHANGELOG.md\nchangelog.d/49-x.md"), 1)
        self.assertEqual(self.check({}, "claude/chore-release-0-12-0", "CHANGELOG.md"), 0)
        self.assertEqual(self.check({}, "claude/chore-50-release-0-12-0", "CHANGELOG.md"), 0)
        self.assertEqual(self.check({}, "claude/feat-49-x", "CHANGELOG.md\nchangelog.d/49-x.md", labels="changelog-edit"), 0)

    def test_changelog_edit_allowed_on_the_main_and_release_heads(self):
        for head in ("main",):
            self.assertEqual(self.check({}, head, "CHANGELOG.md\nplugins/botvaerk/plugin.json"), 0, head)
        # lookalikes are still judged
        for head in ("mainline", "rc/2026-12-10", "batch/118-rc-flow", "claude/feat-49-x"):
            self.assertEqual(self.check({}, head, "CHANGELOG.md\nchangelog.d/49-x.md"), 1, head)


class Assemble(unittest.TestCase):
    def setup(self, d, fragments, changelog="# Changelog\n\n<!-- note -->\n\n## 0.1.0\n- old\n"):
        for rel, text in fragments.items():
            write(d, "changelog.d/" + rel, text)
        write(d, "CHANGELOG.md", changelog)
        return os.path.join(d, "changelog.d"), os.path.join(d, "CHANGELOG.md")

    def test_assemble(self):
        with tempfile.TemporaryDirectory() as d:
            frag, log = self.setup(d, {"7-b.md": "- b\n", "10-a.md": "a\n", "README.md": "rule\n"})
            self.assertEqual(run("assemble_changelog.py", "0.2.0", frag, log)[0], 0)
            text = open(log).read()
            self.assertEqual(text, "# Changelog\n\n<!-- note -->\n\n## 0.2.0\n- a\n- b\n\n## 0.1.0\n- old\n")
            self.assertEqual(sorted(os.listdir(frag)), ["README.md"])

    def test_no_fragments_or_duplicate_version(self):
        with tempfile.TemporaryDirectory() as d:
            frag, log = self.setup(d, {"README.md": "x\n"})
            self.assertEqual(run("assemble_changelog.py", "0.2.0", frag, log)[0], 1)
        with tempfile.TemporaryDirectory() as d:
            frag, log = self.setup(d, {"1-a.md": "- a\n"})
            self.assertEqual(run("assemble_changelog.py", "0.1.0", frag, log)[0], 1)
            self.assertEqual(run("assemble_changelog.py", "x", frag, log)[0], 1)
            self.assertTrue(os.path.exists(os.path.join(frag, "1-a.md")))

    def test_assemble_sets_every_version(self):
        with tempfile.TemporaryDirectory() as d:
            frag, log = self.setup(d, {"1-a.md": "- a\n"})
            write(d, "plugins/botvaerk/.claude-plugin/plugin.json", '{"name": "a", "version": "0.1.0"}')
            write(d, "toolkit/VERSION", "0.1.0\n")
            self.assertEqual(run("assemble_changelog.py", "0.2.0", frag, log)[0], 0)
            with open(os.path.join(d, "plugins/botvaerk/.claude-plugin/plugin.json")) as f:
                self.assertEqual(json.load(f), {"name": "a", "version": "0.2.0"})
            with open(os.path.join(d, "toolkit/VERSION")) as f:
                self.assertEqual(f.read(), "0.2.0\n")


if __name__ == "__main__":
    unittest.main()


class SilentEmptyRule(unittest.TestCase):
    """The QA step that probes for silent empty results, and the lesson behind it (#309)."""

    def read(self, path):
        with open(os.path.join(os.path.dirname(__file__), "..", path), encoding="utf-8") as f:
            return f.read()

    def test_qa_skill_has_the_step(self):
        skill = self.read("plugins/botvaerk/skills/qa/SKILL.md")
        steps = [line for line in skill.splitlines() if "**Probe silent empties.**" in line]
        self.assertEqual(len(steps), 1)
        for phrase in ("make its data source raise", "instead of returning an empty result",
                       "state read once before a loop", "failing fake-error run"):
            self.assertIn(phrase, steps[0])

    def test_lesson_exists(self):
        lesson = self.read("learning/ledger/silent-empty-result.md")
        self.assertIn("id: silent-empty-result\n", lesson)


class KubectlRule(unittest.TestCase):
    """The agents' kubectl rule (the owner, 2026-12-22): diagnose and heal on any cluster, lasting change through GitOps."""
    ROOT = os.path.dirname(HERE)

    def read(self, rel):
        with open(os.path.join(self.ROOT, rel)) as f:
            return f.read()

    def test_new_rule_is_in_both_skills(self):
        dev = self.read("plugins/botvaerk/skills/devsecops/SKILL.md")
        dep = self.read("plugins/botvaerk/skills/deploy/SKILL.md")
        for text in (dev, dep):
            self.assertIn("production", text)
            self.assertIn("never break anything", text.lower())
        self.assertIn("diagnosis", dev)
        self.assertIn("say what you did", dev)
        self.assertIn("through a PR", dev)
        self.assertIn("through Git", dep)
        self.assertIn("say what you did afterwards", dep)

    def test_rule_keeps_its_limits_and_is_project_dependent(self):
        dev = self.read("plugins/botvaerk/skills/devsecops/SKILL.md")
        dep = self.read("plugins/botvaerk/skills/deploy/SKILL.md")
        loop = self.read("plugins/botvaerk/skills/outcome-loop/SKILL.md")
        tpl = self.read("plugins/botvaerk/templates/profile.md")
        for needle in ("Never delete data or volumes", "never change RBAC", "smallest reversible step",
                       "`Cluster access` grant", "read-only checks", "never `kubectl apply` or `helm install` by hand"):
            self.assertIn(needle, dev)
        self.assertIn("## Cluster access", tpl)
        self.assertIn("kubectl grant: none", tpl)
        for text in (dep, loop):
            self.assertIn("`Cluster access` grant", text)
        low = (dev + dep + loop).lower()
        for bad in ("agents must not touch a cluster", "cluster-changing commands", "may use `kubectl` on any cluster"):
            self.assertNotIn(bad, low)
        self.assertNotIn("lets agents run `kubectl apply`", low)
        self.assertNotIn("`kubectl apply` is allowed", low)

    def test_old_never_kubectl_wording_is_gone(self):
        banned = ("never run `kubectl`", "never deploy with `kubectl`", "never change a cluster yourself",
                  "propose the command; the owner runs it", "never runs them", "propose cluster commands instead of running them",
                  "runs any cluster command", "holds no prod credentials", "cluster-changing commands", "touch a cluster",
                  "on any cluster, production included, for diagnosis")
        for top in ("plugins", "docs", "examples"):
            for dp, _, files in os.walk(os.path.join(self.ROOT, top)):
                for fn in files:
                    if fn.endswith((".md", ".json", ".yml", ".yaml", ".example")):
                        with open(os.path.join(dp, fn), errors="ignore") as f:
                            low = f.read().lower()
                        for b in banned:
                            self.assertNotIn(b, low, f"{os.path.join(dp, fn)} still says: {b}")
