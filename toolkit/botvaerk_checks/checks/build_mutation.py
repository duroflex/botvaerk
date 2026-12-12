"""Mutation score on the CHANGED Python lines of the PR is at or above params threshold (default 80).

Python files changed by the PR (test files excluded, params exclude_globs) are mutation-tested on their changed
lines only. No changed Python code: PASS, "n/a: no changed code". Changed Python code but no tool result: FAIL,
never a silent skip. The tool is injected: the default runner reads the report at params report_path
(default "mutation-report.json"): {"scope": "changed-lines", "mutants": N, "killed": K}.
"""
import fnmatch
import json

from ..api import Result, Status

DEFAULT_THRESHOLD = 80
DEFAULT_REPORT = "mutation-report.json"
DEFAULT_EXCLUDES = ["test_*.py", "*_test.py", "tests/*", "*/tests/*", "conftest.py"]


class ToolMissing(Exception):
    """The mutation tool or its report is not available; the message says how to fix it."""


def report_runner(ctx, files, params):
    """Default runner: read the committed/CI-produced report. Returns (mutants, killed)."""
    path = params.get("report_path") or DEFAULT_REPORT
    text = ctx.read(path)
    if text is None:
        raise ToolMissing(f"{len(files)} changed Python files but {path} is missing; run the mutation tool on the changed lines and write the report")
    try:
        data = json.loads(text)
        mutants, killed, scope = data["mutants"], data["killed"], data.get("scope")
    except (ValueError, KeyError, TypeError):
        raise ToolMissing(f'{path} is not valid JSON of the form {{"scope": "changed-lines", "mutants": N, "killed": K}}')
    if scope != "changed-lines":
        raise ToolMissing(f'{path} must have "scope": "changed-lines"; a whole-repo score does not judge this PR')
    if not all(isinstance(n, int) and not isinstance(n, bool) and n >= 0 for n in (mutants, killed)) or killed > mutants:
        raise ToolMissing(f"{path} has impossible counts (mutants {mutants!r}, killed {killed!r})")
    return mutants, killed


class Mutation:
    id = "build.mutation"
    stage = "build"
    owner = "qa"
    events = frozenset({"pr", "local"})
    requires = frozenset({"changed_files"})

    def __init__(self, runner=report_runner):
        self._runner = runner  # runner(ctx, files, params) -> (mutants, killed); raises ToolMissing

    def run(self, ctx):
        params = ctx.config.params(self.id)
        excludes = params.get("exclude_globs") or DEFAULT_EXCLUDES
        files = sorted({f for f in ctx.changed_files
                        if f.endswith(".py") and not any(fnmatch.fnmatchcase(f, g) for g in excludes)})
        if not files:
            return Result(self.id, Status.PASS, evidence="n/a: no changed code")
        threshold = params.get("threshold", DEFAULT_THRESHOLD)
        try:
            mutants, killed = self._runner(ctx, files, params)
        except ToolMissing as e:
            return Result(self.id, Status.FAIL, (str(e),), f"{len(files)} changed Python files")
        if mutants == 0:
            return Result(self.id, Status.FAIL, ("no mutants were generated for the changed lines; the tool did not run on them (or waive with a reason)",),
                          f"{len(files)} changed Python files")
        score = 100 * killed / mutants
        evidence = f"{killed}/{mutants} mutants killed = {score:.0f}%, threshold {threshold}%, {len(files)} files"
        if score < threshold:
            return Result(self.id, Status.FAIL, (f"mutation score {score:.0f}% on changed lines is below {threshold}%; "
                                                 f"{mutants - killed} mutants survived, add tests that fail when the code is wrong",), evidence)
        return Result(self.id, Status.PASS, evidence=evidence)


CHECKS = [Mutation()]
