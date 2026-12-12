"""Mutation score on the CHANGED Python lines of the PR is at or above params threshold (default 80).

Python files changed by the PR (test files excluded, files deleted by the PR do not count) are mutation-tested on their
changed lines only. No changed Python code: PASS, "n/a: no changed code". Changed code but no trustworthy tool result:
FAIL, never a silent skip.

The report is never self-attested. It is produced by a trusted CI step that runs BEFORE the checks and writes it to an
absolute path OUTSIDE the checkout; the runner learns the path from the env var BOTVAERK_MUTATION_REPORT (or params
report_path, absolute). A report committed in the PR is refused. The report must say
{"scope": "changed-lines", "head_sha": "<sha of the PR head>", "files": [every changed non-test .py file it covered],
"mutants": N, "killed": K}; a report for another sha, or that misses a changed file, fails. The tool is injectable.
Params: threshold (whole number 1..100, default 80), exclude_globs (list of text), report_path.
"""
import fnmatch
import json
import os

from ..api import Result, Status

DEFAULT_THRESHOLD = 80
ENV_REPORT = "BOTVAERK_MUTATION_REPORT"
COMMITTED_REPORT = "mutation-report.json"  # a report with this name in the PR is refused
TEST_FILE_GLOBS = ("test_*.py", "*_test.py", "conftest.py")
TEST_DIRS = ("tests", "test")
CODE_SUFFIXES = (".py", ".pyw")


class ToolMissing(Exception):
    """The mutation tool or its report is not available or not trustworthy; the message says how to fix it."""


class ParamError(ValueError):
    pass


def is_test_path(path, globs=None):
    """Test files by path COMPONENT: a tests/ or test/ folder anywhere, or a test file name. Custom `globs` replace the defaults."""
    parts = path.split("/")
    if globs is None:
        return any(d in TEST_DIRS for d in parts[:-1]) or any(fnmatch.fnmatchcase(parts[-1], g) for g in TEST_FILE_GLOBS)
    return any(fnmatch.fnmatchcase(path, g) or fnmatch.fnmatchcase(parts[-1], g) for g in globs)


def read_params(params):
    """(threshold, exclude_globs or None). Raises ParamError for a value of the wrong type or one that would hide everything."""
    threshold = params.get("threshold", DEFAULT_THRESHOLD)
    if not isinstance(threshold, int) or isinstance(threshold, bool) or not 1 <= threshold <= 100:
        raise ParamError(f"params threshold must be a whole number from 1 to 100, got {threshold!r}")
    globs = params.get("exclude_globs")
    if globs is not None:
        if not isinstance(globs, list) or not all(isinstance(g, str) and g.strip() for g in globs):
            raise ParamError("params exclude_globs must be a list of non-empty text patterns")
        for g in globs:
            if not g.strip("*?/.") or g in ("*.py", "**/*.py"):
                raise ParamError(f"params exclude_globs pattern {g!r} would exclude all code; name a folder or file")
    return threshold, globs


def _inside(path, root):
    real, base = os.path.realpath(path), os.path.realpath(root)
    return real == base or real.startswith(base + os.sep)


def _checkout_roots(ctx):
    return [os.getcwd(), *filter(None, [getattr(ctx, "trusted_dir", None), *getattr(ctx, "checkout_roots", [])])]


def report_runner(ctx, files, params):
    """Default runner: read the report a trusted CI step wrote outside the checkout. Returns (mutants, killed)."""
    committed = [p for p in getattr(ctx, "tree", []) if p.split("/")[-1] == COMMITTED_REPORT]
    if committed or ctx.read(COMMITTED_REPORT) is not None:
        raise ToolMissing(f"the PR commits a mutation report ({', '.join(committed) or COMMITTED_REPORT}); a report the PR wrote about itself "
                          f"is not evidence. Remove it; CI writes the report outside the checkout and passes its path in {ENV_REPORT}")
    path = os.environ.get(ENV_REPORT) or params.get("report_path")
    if not isinstance(path, str) or not path:
        raise ToolMissing(f"{len(files)} changed Python files but no CI report: a trusted CI step must run the mutation tool on the changed lines, "
                          f"write the report outside the checkout and set {ENV_REPORT}=/absolute/path")
    if not os.path.isabs(path):
        raise ToolMissing(f"the report path {path!r} is not absolute; use an absolute path outside the checkout")
    if any(_inside(path, r) for r in _checkout_roots(ctx)):
        raise ToolMissing(f"the report {path} is inside the checkout, where the PR could have written it; write it outside the checkout")
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError) as e:
        raise ToolMissing(f"cannot read the CI mutation report {path} ({type(e).__name__}); did the CI step run before the checks?") from e
    shape = f'{{"scope": "changed-lines", "head_sha": "<sha>", "files": [...], "mutants": N, "killed": K}}'
    try:
        data = json.loads(text)
        mutants, killed, scope = data["mutants"], data["killed"], data.get("scope")
        sha, covered = data.get("head_sha"), data.get("files")
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise ToolMissing(f"{path} is not valid JSON of the form {shape}")
    if scope != "changed-lines":
        raise ToolMissing(f'{path} must have "scope": "changed-lines"; a whole-repo score does not judge this PR')
    head = getattr(ctx, "head_sha", None)
    if not head or sha != head:
        raise ToolMissing(f"the report is for head_sha {sha!r}, this PR head is {head!r}; rerun the mutation tool on the current head")
    if not isinstance(covered, list) or not all(isinstance(c, str) for c in covered):
        raise ToolMissing(f'{path} needs "files": the list of changed files the tool covered')
    missing = sorted(set(files) - set(covered))
    if missing:
        raise ToolMissing(f"the report does not cover changed files: {', '.join(missing)}; run the mutation tool on all changed code")
    if not all(isinstance(n, int) and not isinstance(n, bool) and n >= 0 for n in (mutants, killed)) or killed > mutants:
        raise ToolMissing(f"{path} has impossible counts (mutants {mutants!r}, killed {killed!r})")
    return mutants, killed


def _is_code(ctx, path):
    if path.endswith(CODE_SUFFIXES):
        return True
    if "." in path.split("/")[-1]:
        return False
    text = ctx.read(path)  # extensionless script with a python shebang
    return bool(text) and text.startswith("#!") and "python" in text.split("\n", 1)[0]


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
        try:
            threshold, globs = read_params(params)
        except ParamError as e:
            return Result(self.id, Status.FAIL, (str(e),), "params")
        tree = set(getattr(ctx, "tree", []))
        changed = {f for f in ctx.changed_files if not is_test_path(f, globs) and _is_code(ctx, f)}
        deleted = {f for f in changed if tree and f not in tree}  # the PR removed these; there is nothing to mutate
        files = sorted(changed - deleted)
        if not files:
            note = f" ({len(deleted)} deleted)" if deleted else ""
            return Result(self.id, Status.PASS, evidence="n/a: no changed code" + note)
        try:
            mutants, killed = self._runner(ctx, files, params)
        except ToolMissing as e:
            return Result(self.id, Status.FAIL, (str(e),), f"{len(files)} changed Python files")
        if mutants == 0:
            return Result(self.id, Status.FAIL, ("no mutants were generated for the changed lines; the tool did not run on them (or waive with a reason)",),
                          f"{len(files)} changed Python files")
        score = 100 * killed / mutants
        evidence = f"{killed}/{mutants} mutants killed = {score:.1f}%, threshold {threshold}%, {len(files)} files"
        if score < threshold:
            return Result(self.id, Status.FAIL, (f"mutation score {score:.1f}% on changed lines is below {threshold}%; "
                                                 f"{mutants - killed} mutants survived, add tests that fail when the code is wrong",), evidence)
        return Result(self.id, Status.PASS, evidence=evidence)


CHECKS = [Mutation()]
