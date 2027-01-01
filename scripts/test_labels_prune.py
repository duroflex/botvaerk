import io
import json
import os
import tempfile
import unittest
import urllib.error

import labels_prune as lp
from tests.path_forge import over

LIST = [{"name": "bug", "reader": "f", "prefix": False}, {"name": "area:", "reader": "f", "prefix": True}]


class FakeApi:
    def __init__(self):
        self.dry_run, self.deleted = False, []

    def paginate(self, path, key=None):
        if path == "labels":
            return [{"name": n} for n in ("bug", "area:ai", "wip", "a b")]
        return [{}, {}] if "wip" in path else []

    def delete(self, path):
        self.deleted.append(path)


def run(*argv):
    with tempfile.TemporaryDirectory() as d:
        f = os.path.join(d, "l.json")
        with open(f, "w") as h:
            json.dump(LIST, h)
        out, api = io.StringIO(), FakeApi()
        code = lp.main([*argv, "--file", f, "--repo", "o/r"], env={}, out=out, forge=over(api))
        return code, out.getvalue(), api


class PruneTest(unittest.TestCase):
    def test_default_lists_with_counts_and_deletes_nothing(self):
        code, out, api = run()
        self.assertEqual(code, 0)
        self.assertIn("not allowed: wip (2 open)", out)
        self.assertIn("not allowed: a b (0 open)", out)
        self.assertNotIn("bug (", out)
        self.assertEqual(api.deleted, [])

    def test_dry_run_flag_deletes_nothing(self):
        self.assertEqual(run("--dry-run")[2].deleted, [])

    def test_check_exits_1_and_deletes_nothing(self):
        code, _, api = run("--check")
        self.assertEqual((code, api.deleted), (1, []))

    def test_apply_deletes(self):
        code, _, api = run("--apply")
        self.assertEqual(code, 0)
        self.assertEqual(api.deleted, ["labels/wip", "labels/a%20b"])

    def test_missing_reader_exits_2(self):
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "l.json")
            open(f, "w").write('[{"name": "x"}]')
            out = io.StringIO()
            self.assertEqual(lp.main(["--file", f], env={}, out=out, forge=over(FakeApi())), 2)
            self.assertIn("no reader", out.getvalue())

    def test_api_error_exits_3_with_one_line_error(self):
        class Boom(FakeApi):
            def paginate(self, path, key=None):
                raise urllib.error.HTTPError("https://api.github.com/x", 403, "Forbidden", {}, None)
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "l.json")
            with open(f, "w") as h:
                json.dump(LIST, h)
            out = io.StringIO()
            self.assertEqual(lp.main(["--file", f, "--repo", "o/r"], env={}, out=out, forge=over(Boom())), 3)
            self.assertEqual(len(out.getvalue().strip().splitlines()), 1)
            self.assertIn("403", out.getvalue())


if __name__ == "__main__":
    unittest.main()
