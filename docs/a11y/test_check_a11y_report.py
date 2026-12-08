import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_a11y_report as c  # noqa: E402


def viol(impact, id_="x"):
    return {"id": id_, "impact": impact, "help": "h", "nodes": [{"target": ["#a"]}]}


class Evaluate(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(c.evaluate({"violations": []})[0], [])

    def test_serious_and_critical_fail(self):
        counted, _ = c.evaluate({"violations": [viol("serious"), viol("critical"), viol("minor")]})
        self.assertEqual(len(counted), 2)

    def test_moderate_minor_pass_by_default(self):
        counted, _ = c.evaluate({"violations": [viol("moderate"), viol("minor")]})
        self.assertEqual(counted, [])

    def test_max_counts_any_impact(self):
        data = {"violations": [viol("minor"), viol("minor")]}
        self.assertEqual(c.evaluate(data, 2)[0], [])
        self.assertEqual(len(c.evaluate(data, 1)[0]), 2)

    def test_list_of_pages(self):
        data = [{"url": "/a", "violations": []}, {"url": "/b", "violations": [viol("critical")]}]
        self.assertEqual(len(c.evaluate(data)[0]), 1)

    def test_malformed(self):
        with self.assertRaises(ValueError):
            c.evaluate({"nope": 1})


class Main(unittest.TestCase):
    def run_main(self, data, *extra):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "r.json")
            with open(path, "w") as f:
                f.write(data if isinstance(data, str) else json.dumps(data))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = c.main([path, *extra])
        return code, out.getvalue()

    def test_pass(self):
        code, out = self.run_main({"violations": [viol("minor")]})
        self.assertEqual(code, 0)
        self.assertNotIn("::error::", out)

    def test_fail_prints_error(self):
        code, out = self.run_main({"violations": [viol("serious", "color-contrast")]})
        self.assertEqual(code, 1)
        self.assertIn("::error::a11y serious color-contrast", out)

    def test_max_option(self):
        code, _ = self.run_main({"violations": [viol("minor")]}, "--max", "0")
        self.assertEqual(code, 1)

    def test_bad_json(self):
        code, out = self.run_main("not json")
        self.assertEqual(code, 2)
        self.assertIn("::error::", out)

    def test_missing_file(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(c.main(["/nonexistent/r.json"]), 2)


if __name__ == "__main__":
    unittest.main()
