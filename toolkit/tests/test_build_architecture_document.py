import os
import tempfile
import unittest
from unittest import mock

from botvaerk_checks.api import Status
from botvaerk_checks.checks import build_architecture_document as mod
from botvaerk_checks.context.fixture import FixtureContext
from botvaerk_checks.context.local import LocalContext
from botvaerk_checks.runner import run_check

DOC = "docs/architecture/architecture-definition.md"
PATTERNS = ["deploy/apps/*/Chart.yaml", "docker/*/Dockerfile"]
CHART = "deploy/apps/x/Chart.yaml"
NAMES = ["Scope and vision", "Principles", "Business architecture", "Data architecture", "Application architecture",
         "Technology architecture", "Building blocks and gap analysis", "Requirements", "Roadmap", "Governance", "Tailoring"]


def doc(names=NAMES, **bodies):
    return "# Title\n\n" + "".join(f"## {i}. {n}\n\n{bodies.get(n.split()[0].lower(), 'text')}\n\n" for i, n in enumerate(names, 1))


def run(text=None, params=None, changes=(), pr=True, tree=()):
    if params is None:
        params = {"document": DOC, "component_paths": PATTERNS}
    data = {"config": {"params": {"build.architecture-document": params}}, "files": {} if text is False else {DOC: text or doc()},
            "pr_file_changes": list(changes), "tree": list(tree)}
    if pr:
        data["pr"] = {"body": ""}
    return mod.ArchitectureDocument().run(FixtureContext(data))


def change(filename, status, old=None):
    return {"filename": filename, "status": status, **({"previous_filename": old} if old else {})}


class SectionsTest(unittest.TestCase):
    def test_sections_come_from_the_template(self):
        self.assertEqual(mod.required_sections(), NAMES)
        self.assertLessEqual(set(mod.ALIASES), {n.casefold() for n in NAMES})

    def test_pass(self):
        r = run(changes=[change("src/a.py", "added")])
        self.assertEqual(r.status, Status.PASS)
        self.assertIn("11 sections, component changes checked", r.evidence)

    def test_pass_without_numbers_other_case_and_aliases(self):
        names = ["Vision", "PRINCIPLES", *NAMES[2:6], "Building blocks and gaps", *NAMES[7:]]
        self.assertEqual(run("".join(f"## {n} ##\ntext\n" for n in names)).status, Status.PASS)

    def test_fail_lists_every_missing_section(self):
        r = run(doc([n for n in NAMES if n not in ("Roadmap", "Principles")]))
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("empty: Principles; Roadmap.", r.findings[0])

    def test_no_substring_guessing(self):
        r = run(doc().replace("Roadmap", "Roadmap ideas").replace("Scope and vision", "Scope"))
        self.assertIn("empty: Scope and vision; Roadmap.", r.findings[0])

    def test_empty_section_is_missing(self):
        for body in ("", "### Only a subheading", "<!-- todo -->", "<!--\ntodo\n-->", "<!-- never closed", "```\n```"):
            with self.subTest(body=body):
                r = run(doc(tailoring=body))
                self.assertEqual(r.status, Status.FAIL)
                self.assertIn("empty: Tailoring.", r.findings[0])

    def test_text_counts(self):
        for body in ("### Sub\ntext", "```\n[a] --> [b]\n```", "~~~\n<!-- in a diagram\n~~~", "<!-- note --> text", "<!--\nx\n--> text"):
            with self.subTest(body=body):
                self.assertEqual(run(doc(principles=body)).status, Status.PASS)

    def test_heading_only_in_code_fence_or_comment_does_not_count(self):
        rest = doc(NAMES[:-1])
        for hidden in ("```markdown\n## 11. Tailoring\ntext\n```\n", "~~~~\n~~~\n## Tailoring\ntext\n~~~~\n",
                       "````\n```\n## Tailoring\ntext\n````\n", "```\n``` not a closer\n## Tailoring\ntext\n```\n",
                       "<!--\n## Tailoring\ntext\n-->\n"):
            with self.subTest(hidden=hidden):
                r = run(rest + hidden)
                self.assertEqual(r.status, Status.FAIL)
                self.assertIn("Tailoring", r.findings[0])

    def test_wrong_level_does_not_count(self):
        self.assertEqual(run(doc().replace("## 11.", "### 11.")).status, Status.FAIL)
        self.assertEqual(run(doc().replace("## 11.", "# 11.")).status, Status.FAIL)

    def test_missing_document_fails(self):
        r = run(False)
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn(f"cannot read {DOC}", r.findings[0])

    def test_unreadable_template_fails(self):
        with mock.patch.object(mod, "TEMPLATE", "/nonexistent/template.md"):
            r = run()
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("template", r.findings[0])


class ConfigTest(unittest.TestCase):
    def test_skip_without_config(self):
        r = mod.ArchitectureDocument().run(FixtureContext({"files": {DOC: doc()}}))
        self.assertEqual(r.status, Status.SKIP)
        self.assertIn("no architecture document configured", r.findings[0])

    def test_bad_config_fails(self):
        bad = [{"component_paths": PATTERNS}, {"document": ""}, {"document": 3}, {"document": "/etc/passwd"},
               {"document": "../x.md"}, {"document": "docs/../../x.md"}, {"document": "~/x.md"}, {"document": "./x.md"},
               {"document": "a\\b.md"}, {"document": DOC, "component_paths": "x"}, {"document": DOC, "component_paths": [1]},
               {"document": DOC, "component_paths": [""]}, {"document": DOC, "component_paths": ["./deploy/*"]},
               {"document": DOC, "component_path": PATTERNS}, {"document": DOC, "planned_paths": "x"},
               {"document": DOC, "planned_paths": [1]}, {"document": DOC, "planned_paths": None},
               {"document": DOC, "planned_paths": ["../x/*"]}]
        for params in bad:
            with self.subTest(params=params):
                r = run(params=params)
                self.assertEqual(r.status, Status.FAIL)
                self.assertIn("params.build.architecture-document", r.findings[0])

    def test_config_that_is_no_object_fails_clearly(self):
        for value in (None, 3, True, "docs/x.md"):
            with self.subTest(value=value):
                ctx = FixtureContext({"config": {"params": {"build.architecture-document": value}}})
                r = run_check(mod.ArchitectureDocument(), ctx)
                self.assertEqual(r.status, Status.FAIL)
                self.assertIn("params.build.architecture-document must be a JSON object", r.findings[0])
                self.assertNotIn("crashed", r.findings[0])

    def test_symlink_out_of_the_checkout_fails_locally(self):
        with tempfile.TemporaryDirectory() as d:
            repo = os.path.join(d, "repo")
            os.makedirs(os.path.join(repo, ".botvaerk"))
            with open(os.path.join(d, "outside.md"), "w") as f:
                f.write(doc())
            with open(os.path.join(repo, "inside.md"), "w") as f:
                f.write(doc())
            os.symlink(os.path.join(d, "outside.md"), os.path.join(repo, "link.md"))
            for name, status in (("link.md", Status.FAIL), ("inside.md", Status.PASS)):
                with open(os.path.join(repo, ".botvaerk", "config.json"), "w") as f:
                    f.write('{"params": {"build.architecture-document": {"document": "%s"}}}' % name)
                ctx = LocalContext(cwd=repo)
                ctx.pr = None
                self.assertEqual(mod.ArchitectureDocument().run(ctx).status, status, name)


class ComponentTest(unittest.TestCase):
    def assert_fails(self, changes, *named):
        r = run(changes=changes)
        self.assertEqual(r.status, Status.FAIL)
        for text in (*named, DOC, "update the document in this PR"):
            self.assertIn(text, r.findings[0])

    def test_added_without_document(self):
        self.assert_fails([change(CHART, "added")], f"added {CHART}")

    def test_deleted(self):
        self.assert_fails([change("docker/api/Dockerfile", "removed")], "removed docker/api/Dockerfile")

    def test_copied(self):
        self.assert_fails([change(CHART, "copied", "other/Chart.yaml")], f"copied {CHART}")

    def test_renamed_into_out_of_and_within(self):
        for new, old in ((CHART, "old/Chart.yaml"), ("old/Chart.yaml", CHART), (CHART, "deploy/apps/y/Chart.yaml")):
            with self.subTest(new=new, old=old):
                self.assert_fails([change(new, "renamed", old)], f"renamed {old} -> {new}")

    def test_added_with_document(self):
        for status in ("modified", "added", "renamed"):
            with self.subTest(status=status):
                self.assertEqual(run(changes=[change(CHART, "added"), change(DOC, status)]).status, Status.PASS)

    def test_removed_document_is_not_an_update(self):
        r = run(changes=[change(CHART, "added"), change(DOC, "removed")])
        self.assertEqual(r.status, Status.FAIL)

    def test_plain_edit_and_other_files_pass(self):
        changes = [change(CHART, "modified"), change("src/a.py", "added"), change("deploy/apps/x/sub/Chart.yaml", "added")]
        self.assertEqual(run(changes=changes).status, Status.PASS)

    def test_missing_section_and_component_are_both_reported(self):
        r = run(doc(NAMES[:-1]), changes=[change(CHART, "added")])
        self.assertEqual(len(r.findings), 2)

    def test_no_pull_request_checks_sections_only(self):
        for kwargs in ({"pr": False, "changes": [change(CHART, "added")]}, {"changes": []}):
            with self.subTest(kwargs=kwargs):
                r = run(**kwargs)
                self.assertEqual(r.status, Status.PASS)
                self.assertIn("no pull request file list", r.evidence)
        self.assertEqual(run(doc(NAMES[:-1]), pr=False).status, Status.FAIL)

    def test_without_component_paths(self):
        for params in ({"document": DOC}, {"document": DOC, "component_paths": []}):
            r = run(params=params, changes=[change(CHART, "added")])
            self.assertEqual(r.status, Status.PASS)
            self.assertIn("no component_paths configured", r.evidence)


class UnmatchedPatternTest(unittest.TestCase):
    TREE = [CHART, "docker/api/Dockerfile", DOC]

    def test_every_pattern_matches(self):
        r = run(tree=self.TREE)
        self.assertEqual((r.status, r.findings), (Status.PASS, ()))

    def test_pattern_without_a_match_is_named(self):
        r = run(params={"document": DOC, "component_paths": [*PATTERNS, "deplyo/*", "charts/"]}, tree=self.TREE)
        self.assertEqual(r.status, Status.WARN)
        self.assertIn("no file in the repo matches 'deplyo/*', 'charts/';", r.findings[0])
        self.assertNotIn(CHART, r.findings[0])

    def test_named_next_to_a_failure(self):
        r = run(doc(NAMES[:-1]), tree=[CHART])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("'docker/*/Dockerfile'", r.findings[-1])

    def test_pr_that_removes_the_last_match(self):
        for gone in (change("docker/api/Dockerfile", "removed"),
                     change("old/Dockerfile", "renamed", "docker/api/Dockerfile")):
            with self.subTest(gone=gone):
                r = run(changes=[gone, change(DOC, "modified")], tree=[CHART, DOC])
                self.assertEqual(r.status, Status.PASS)

    def test_without_a_file_list(self):
        r = run()
        self.assertEqual(r.status, Status.PASS)
        self.assertIn("patterns not checked for matches", r.evidence)


class PlannedPathsTest(unittest.TestCase):
    PARAMS = {"document": DOC, "component_paths": PATTERNS, "planned_paths": ["charts/"]}

    def test_change_under_a_planned_path_asks_for_the_document(self):
        for params in (self.PARAMS, {"document": DOC, "planned_paths": ["charts/"]}):
            with self.subTest(params=params):
                r = run(params=params, changes=[change("charts/x/Chart.yaml", "added")])
                self.assertEqual(r.status, Status.FAIL)
                self.assertIn("added charts/x/Chart.yaml", r.findings[0])

    def test_unmatched_planned_path_does_not_warn(self):
        for params in (self.PARAMS, {"document": DOC, "planned_paths": ["charts/"]}):
            with self.subTest(params=params):
                r = run(params=params, tree=UnmatchedPatternTest.TREE)
                self.assertEqual((r.status, r.findings), (Status.PASS, ()))
                self.assertIn("component changes", r.evidence)
                self.assertNotIn("patterns not checked", r.evidence)

    def test_other_unmatched_pattern_still_warns(self):
        r = run(params={**self.PARAMS, "component_paths": [*PATTERNS, "deplyo/*"]}, tree=UnmatchedPatternTest.TREE)
        self.assertEqual(r.status, Status.WARN)
        self.assertIn("'deplyo/*'", r.findings[0])
        self.assertNotIn("charts/", r.findings[0])


if __name__ == "__main__":
    unittest.main()
