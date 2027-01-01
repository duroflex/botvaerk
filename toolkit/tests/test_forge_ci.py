import contextlib
import io
import json
import os
import tempfile
import unittest

from botvaerk_forge import UnknownForge, ci


def printed(fn, *args, **kw):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        fn(*args, **kw)
    return out.getvalue()


class CiTest(unittest.TestCase):
    def test_what_the_job_says(self):
        env = {"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t", "GITHUB_EVENT_NAME": "push", "GITHUB_RUN_ID": "5",
               "GITHUB_REF_NAME": "main", "GITHUB_WORKFLOW_REF": "o/r/w.yml@x", "GITHUB_EVENT_PATH": "/e"}
        self.assertEqual([f(env) for f in (ci.repo, ci.token, ci.event_name, ci.run_id, ci.ref_name, ci.workflow_ref, ci.event_path)],
                         ["o/r", "t", "push", "5", "main", "o/r/w.yml@x", "/e"])
        self.assertEqual((ci.repo({}), ci.var("repo", {})), ("", "GITHUB_REPOSITORY"))
        with self.assertRaises(UnknownForge):
            ci.repo({"BOTVAERK_FORGE": "other"})

    def test_event_summary_and_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            event, summary, output = (os.path.join(tmp, n) for n in ("e.json", "s.md", "o"))
            with open(event, "w", encoding="utf-8") as f:
                json.dump({"a": 1}, f)
            env = {"GITHUB_EVENT_PATH": event, "GITHUB_STEP_SUMMARY": summary, "GITHUB_OUTPUT": output}
            self.assertEqual(ci.event(env=env), {"a": 1})
            self.assertTrue(ci.write_summary("x", env))
            ci.write_summary("y\n", env)
            ci.set_output("one", "v", env)
            ci.set_output("two", "a\nevil=1", env)
            with open(summary, encoding="utf-8") as f:
                self.assertEqual(f.read(), "xy\n")
            with open(output, encoding="utf-8") as f:
                lines = f.read().split("\n")
        mark = lines[1].removeprefix("two<<")
        self.assertEqual(lines, ["one=v", f"two<<{mark}", "a", "evil=1", mark, ""])
        self.assertTrue(mark.startswith("EOF_"))
        self.assertFalse(ci.write_summary("x", {}))
        with self.assertRaises(ValueError):
            ci.set_output("a=b", "v", {})

    def test_log_commands_stay_on_one_line(self):
        self.assertEqual(printed(ci.error, "no\n::add-mask::x 5%\r"), "::error::no%0A::add-mask::x 5%25%0D\n")
        self.assertEqual(printed(ci.warning, "w", title="a: b, c"), "::warning title=a%3A b%2C c::w\n")


if __name__ == "__main__":
    unittest.main()
