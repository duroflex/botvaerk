import unittest

from botvaerk_checks.api import Status
from botvaerk_checks.checks.any_context_lint import ContextLint
from botvaerk_checks.context.fixture import FixtureContext

ID = "any.context-lint"


def run(files, extra_tree=(), params=None):
    d = {"tree": list(files) + list(extra_tree), "files": files}
    d["tree"] = sorted(set(d["tree"]))
    if params:
        d["config"] = {"params": {ID: params}}
    return ContextLint().run(FixtureContext(d))


BASE = ["src/app.py", "docs/guide.md", "docs/img/a.png"]


class ContextLintTest(unittest.TestCase):
    def test_pass(self):
        r = run({"README.md": "See `src/app.py` and [g](docs/guide.md)."}, BASE + ["README.md"])
        self.assertEqual(r.status, Status.PASS)

    def test_skip_empty_tree(self):
        r = ContextLint().run(FixtureContext())
        self.assertEqual(r.status, Status.SKIP)
        self.assertTrue(r.findings[0].strip())

    def test_phrase_fail_with_reason_and_line(self):
        r = run({"a.md": "ok\nUse the Old Thing here\n"}, ["a.md"],
                {"deprecated_phrases": [{"phrase": "old thing", "reason": "renamed to New"}]})
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("a.md:2", r.findings[0])
        self.assertIn("renamed to New", r.findings[0])

    def test_phrase_plain_string(self):
        r = run({"a.md": "legacy"}, ["a.md"], {"deprecated_phrases": ["LEGACY"]})
        self.assertEqual(r.status, Status.FAIL)

    def test_no_phrases_passes(self):
        self.assertEqual(run({"a.md": "legacy"}, ["a.md"]).status, Status.PASS)

    def test_phrase_ignore_paths_per_phrase_and_global(self):
        files = {"docs/h.md": "legacy", "b.md": "fine"}
        ph = [{"phrase": "legacy", "ignore_paths": ["docs/*"]}]
        self.assertEqual(run(files, list(files), {"deprecated_phrases": ph}).status, Status.PASS)
        self.assertEqual(run(files, list(files), {"deprecated_phrases": ["legacy"], "ignore_paths": ["docs/*"]}).status, Status.PASS)

    def test_allow_marker(self):
        r = run({"a.md": "legacy <!-- lint:allow -->\n`nope/x.py` lint:allow"}, ["a.md", "src/x"],
                {"deprecated_phrases": ["legacy"]})
        self.assertEqual(r.status, Status.PASS)

    def test_dead_backtick_path(self):
        r = run({"a.md": "run `src/gone.py:12` now"}, BASE + ["a.md"])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("a.md:1", r.findings[0])
        self.assertIn("src/gone.py", r.findings[0])

    def test_prose_with_unknown_top_segment_ignored(self):
        r = run({"a.md": "pick `read/write` or `and/or` or `foo/bar.md`"}, BASE + ["a.md"])
        self.assertEqual(r.status, Status.PASS)

    def test_placeholders_and_urls_ignored(self):
        r = run({"a.md": "`src/<name>.py` `src/*.py` `src/{a,b}` `$HOME/src/x` `https://x.dk/src/a` `src/a | b` `src/a b`"}, BASE + ["a.md"])
        self.assertEqual(r.status, Status.PASS)

    def test_fenced_block_skipped(self):
        r = run({"a.md": "```\n`src/gone.py`\n[x](nope/y.md)\n```\nafter"}, BASE + ["a.md"])
        self.assertEqual(r.status, Status.PASS)

    def test_fenced_block_still_checked_for_phrases(self):
        r = run({"a.md": "```\nlegacy\n```"}, ["a.md"], {"deprecated_phrases": ["legacy"]})
        self.assertEqual(r.status, Status.FAIL)

    def test_after_fence_checked_again(self):
        r = run({"a.md": "```\nx\n```\n`src/gone.py`"}, BASE + ["a.md"])
        self.assertEqual(r.status, Status.FAIL)

    def test_anchor_and_url_links(self):
        r = run({"a.md": "[a](#top) [b](https://x.dk/q) [c](docs/guide.md#intro) [d](mailto:x@y.dk) `docs/guide.md#intro`"}, BASE + ["a.md"])
        self.assertEqual(r.status, Status.PASS)

    def test_directory_path(self):
        r = run({"a.md": "see `docs/` and `docs/img` and [i](docs/img/)"}, BASE + ["a.md"])
        self.assertEqual(r.status, Status.PASS)

    def test_dead_directory(self):
        self.assertEqual(run({"a.md": "see `docs/missing/`"}, BASE + ["a.md"]).status, Status.FAIL)

    def test_relative_link_resolves_from_file_dir(self):
        files = {"docs/a.md": "[g](guide.md) [i](img/a.png) [r](../src/app.py)"}
        self.assertEqual(run(files, BASE + ["docs/a.md"]).status, Status.PASS)
        bad = {"docs/a.md": "[g](src/app.py)"}
        r = run(bad, BASE + ["docs/a.md"])
        self.assertEqual(r.status, Status.FAIL)
        self.assertIn("docs/a.md:1", r.findings[0])

    def _fails(self, files, extra=(), params=None, needle=None):
        r = run(files, BASE + list(extra) + list(files), params)
        self.assertEqual(r.status, Status.FAIL, r.findings)
        if needle:
            self.assertTrue(any(needle in x for x in r.findings), r.findings)
        return r

    def _passes(self, files, extra=(), params=None):
        r = run(files, BASE + list(extra) + list(files), params)
        self.assertEqual(r.status, Status.PASS, r.findings)

    def test_dotdot_link_alive_and_dead(self):
        self._passes({"docs/a.md": "[r](../src/app.py) [r](./../src/app.py#x)"})
        self._fails({"docs/a.md": "[r](../src/gone.py)"}, needle="../src/gone.py")

    def test_dotdot_escaping_root(self):
        self._fails({"a.md": "[r](../x.md)"}, needle="outside the repository")
        self._fails({"docs/a.md": "[r](../../x.md)"}, needle="outside the repository")

    def test_backtick_relative_to_doc_dir(self):
        self._passes({"rag/CHECKLIST.md": "`tests/test_c.py`"}, extra=["rag/tests/test_c.py"])
        self._fails({"rag/CHECKLIST.md": "`tests/gone.py`"}, extra=["rag/tests/test_c.py"], needle="tests/gone.py")

    def test_link_in_inline_code_skipped(self):
        self._passes({"a.md": "write `[text](nope.md)` like so"})
        self._fails({"a.md": "`x` [text](nope.md)"})

    def test_fences(self):
        self._passes({"a.md": "- item\n\n    ```\n    `src/gone.py`\n    ```\n"})
        self._passes({"a.md": "````\n```python\n`src/gone.py`\n```\n````\n"})
        self._passes({"a.md": "~~~\n`src/gone.py`\n```\n`src/gone.py`\n~~~\n"})
        self._fails({"a.md": "```\ncode\n```\n`src/gone.py`\n"})

    def test_indented_code_block(self):
        self._passes({"a.md": "text\n\n    `src/gone.py`\n"})
        self._fails({"a.md": "- item\n\n    `src/gone.py` continues the item\n"})

    def test_reference_definition_and_html(self):
        self._passes({"a.md": "[r]: src/app.py\n[f]: https://x.dk/y\n"})
        self._fails({"a.md": "[r]: gone.md \"t\"\n"}, needle="gone.md")
        self._fails({"a.md": "<a href=\"gone.md\">x</a>"}, needle="gone.md")
        self._fails({"a.md": "<img src='img/gone.png'>"}, needle="img/gone.png")
        self._passes({"docs/a.md": "<img src=\"img/a.png\">"})

    def test_param_shapes(self):
        for key in ("ignore_paths", "ignore_targets", "deprecated_phrases"):
            for bad in ("x/*", 5, {"a": 1}):
                r = self._fails({"a.md": "hi"}, params={key: bad}, needle=key)
        self._fails({"a.md": "`src/gone.py`"}, params={"ignore_targets": "*"}, needle="src/gone.py")
        self._fails({"a.md": "hi"}, params={"ignore_targets": [None, "x/*"]}, needle="null entries")
        self._fails({"a.md": "legacy"}, params={"deprecated_phrases": [None, "legacy"]}, needle="null entries")
        self._fails({"a.md": "hi"}, params={"deprecated_phrases": [5]}, needle="deprecated_phrases")

    def test_backtick_resolves_from_root_not_file_dir(self):
        self.assertEqual(run({"docs/a.md": "`docs/guide.md`"}, BASE + ["docs/a.md"]).status, Status.PASS)

    def test_ignore_targets_and_paths(self):
        files = {"a.md": "`src/gen/x.py` [l](gen/y.md)"}
        self.assertEqual(run(files, BASE + ["a.md"]).status, Status.FAIL)
        self.assertEqual(run(files, BASE + ["a.md"], {"ignore_targets": ["src/gen/*", "gen/*"]}).status, Status.PASS)
        self.assertEqual(run(files, BASE + ["a.md"], {"ignore_paths": ["a.md"]}).status, Status.PASS)

    def test_only_md_files_read(self):
        r = run({"x.txt": "`src/gone.py`"}, BASE + ["x.txt"])
        self.assertEqual(r.status, Status.PASS)

    def test_cap_at_50(self):
        text = "\n".join(f"`src/gone{i}.py`" for i in range(60))
        r = run({"a.md": text}, BASE + ["a.md"])
        self.assertEqual(r.status, Status.FAIL)
        self.assertEqual(len(r.findings), 50)
        self.assertIn("and 11 more", r.findings[-1])


if __name__ == "__main__":
    unittest.main()
