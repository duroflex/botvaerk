"""`reusable-merge-bot.yml`: a caller without `push_environment` attaches no environment (no deployment record).

Text checks only, standard library only (no YAML parser in CI). Assumption, NOT tested against GitHub: GitHub treats an
`environment:` expression that evaluates to the empty string as no environment, so the job creates no deployment record.
What these tests prove is the part this repository controls: the only source of the environment is the input, and its
default is the empty string.
"""
import os
import re
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
WORKFLOW = os.path.join(ROOT, ".github", "workflows", "reusable-merge-bot.yml")
EXPRESSION = "${{ inputs.push_environment }}"


def lines():
    with open(WORKFLOW, encoding="utf-8") as f:
        return f.read().splitlines()


def indent(line):
    return len(line) - len(line.lstrip(" "))


def block(header):
    """Lines nested under the unique line `header` (compared stripped, at any indent), without comments."""
    ls = lines()
    starts = [i for i, l in enumerate(ls) if l.strip() == header and not l.lstrip().startswith("#")]
    assert len(starts) == 1, (header, starts)
    base = indent(ls[starts[0]])
    out = []
    for l in ls[starts[0] + 1:]:
        if l.strip() and not l.lstrip().startswith("#"):
            if indent(l) <= base:
                break
            out.append(l)
    return out


def jobs():
    """Job id -> its lines (the lines indented under `jobs:`, one block per two-space key)."""
    body = block("jobs:")
    result, current = {}, None
    for l in body:
        if indent(l) == 2 and l.strip().endswith(":"):
            current = l.strip()[:-1]
            result[current] = []
        elif current:
            result[current].append(l)
    return result


def environment_lines(job_lines):
    # A job's own `environment:` key sits at the job-property indent (4); deeper keys (env:, with:) are not it.
    return [l.strip() for l in job_lines if indent(l) == 4 and l.strip().startswith("environment:")]


class PushEnvironmentInputTest(unittest.TestCase):
    def test_input_is_an_optional_string_defaulting_to_empty(self):
        spec = block("push_environment:")
        keys = {m.group(1): m.group(2).strip() for m in (re.match(r"\s*(\w+):\s*(.*)$", l) for l in spec) if m}
        self.assertEqual(keys.get("type"), "string")
        self.assertEqual(keys.get("required"), "false")
        self.assertEqual(keys.get("default"), '""')

    def test_input_is_declared_under_workflow_call(self):
        inputs = block("inputs:")
        self.assertIn("      push_environment:", inputs)


class EnvironmentOnlyFromInputTest(unittest.TestCase):
    def test_there_is_a_job_that_declares_an_environment(self):
        self.assertTrue(any(environment_lines(v) for v in jobs().values()))

    def test_every_environment_comes_only_from_the_input(self):
        for name, job in jobs().items():
            for env in environment_lines(job):
                self.assertEqual(env, "environment: " + EXPRESSION, "job %s: %s" % (name, env))

    def test_no_literal_environment_anywhere_in_the_workflow(self):
        # Any `environment:` key outside comments (also in a nested mapping form) must be the input expression.
        for l in lines():
            s = l.strip()
            if s.startswith("#") or not re.match(r"environment\s*:", s):
                continue
            self.assertEqual(s, "environment: " + EXPRESSION, s)

    def test_the_job_that_mints_the_app_token_is_the_one_with_the_environment(self):
        # The App secrets are passed in the job that declares the environment (so they resolve from it, or are empty).
        for name, job in jobs().items():
            if any("PUSH_APP_PRIVATE_KEY" in l for l in job):
                self.assertTrue(environment_lines(job), name)


if __name__ == "__main__":
    unittest.main()
