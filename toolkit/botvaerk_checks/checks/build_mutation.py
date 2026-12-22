"""Mutation score on the CHANGED Python lines of the PR is at or above params threshold (default 80).

Python files changed by the PR (test files excluded, files deleted by the PR do not count) are mutation-tested on their
changed lines only. No changed Python code: PASS, "n/a: no changed code". Changed code but no trustworthy tool result:
FAIL, never a silent skip.

The check is INERT (SKIP, with the reason) until the trusted config sets params enabled: true, so a project that has not set
up a mutation job is not broken by it.

The report is never self-attested. A SEPARATE trusted CI job (the judging job lists it under `needs:`) runs the mutation tool
and uploads the report as an artifact; the judging job downloads it to an absolute path outside the checkout and names it in the
trusted config params report_path (absolute). The environment is NOT consulted: the PR's code could set a variable. The path is
resolved through symlinks and refused when it, or its target, lies in the checkout, the trusted root or the data root. A report
committed in the PR is refused. The report must say
{"scope": "changed-lines", "head_sha": "<sha of the PR head>", "files": [every changed non-test .py file it covered],
"mutants": N, "killed": K}; a report for another sha, or that misses a changed file, fails.
When the tool generated NO mutants the report must also say why: `"mutable_lines": M`, the number of changed lines of the covered
files that the tool can mutate (some mutation operator of the tool applies to the line; computed by the tool). A line it cannot
mutate is not only a docstring, comment or blank line: with the tool's operator set it can also be a string, an import or other
code. `mutants: 0` and `mutable_lines: 0` is PASS ("no mutable lines changed: the tool has no mutation operator for any changed
line", with the optional `non_mutable_lines` count);
`mutants: 0` with `mutable_lines` above 0, or without the field, or with `total_candidates` above 0, or with an `error` key (any value, even empty or null), or with `capped: true`, is FAIL.
The `error` and line-count checks also apply when there are mutants.
What this does NOT stop: PR code that runs in the same job as the mutation tool can still write a forged report; the binding to
the head sha, the files list and the separate job make that a deliberate act, not an accident. The tool is injectable.
Params: enabled (true), threshold (whole number 1..100, default 80), exclude_globs (list of text; each must name a test
path: a `test`/`tests` folder segment, or a file name starting `test_` or ending `_test.py`), report_path.
"""
import fnmatch
import json
import os

from ..api import Result, Status

DEFAULT_THRESHOLD = 80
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
    return any(_glob_matches(parts, g) for g in globs)


def _glob_matches(parts, g):
    """A glob without `/` matches the file name only (`test_*` never matches `test_data/prod.py`). A glob with a test/tests folder segment
    matches the whole path (`*` may cross folders); any other glob with `/` matches folder by folder (same number of segments)."""
    gp = g.strip().split("/")
    if len(gp) == 1:
        return fnmatch.fnmatchcase(parts[-1], g.strip())
    if any(p in TEST_DIRS for p in gp):
        return fnmatch.fnmatchcase("/".join(parts), g.strip())
    return len(gp) == len(parts) and all(fnmatch.fnmatchcase(a, b) for a, b in zip(parts, gp))


def _test_only_glob(g):
    """True when the glob can only match test paths: a literal test/tests folder segment, or a last segment that starts with
    the literal `test_` or ends with the literal `_test.py` (and so cannot match every .py file)."""
    parts = g.strip().split("/")
    return any(p in TEST_DIRS for p in parts) or parts[-1].startswith("test_") or parts[-1].endswith("_test.py")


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
            if not _test_only_glob(g):
                raise ParamError(f"params exclude_globs pattern {g!r} may match code that is not a test; each pattern needs a "
                                 "`test` or `tests` folder segment, or a file name starting test_ or ending _test.py")
    return threshold, globs


def _inside(path, root):
    real, base = os.path.realpath(path), os.path.realpath(root)
    return real == base or real.startswith(base + os.sep)


def _checkout_roots(ctx):
    return [os.getcwd(), *filter(None, [getattr(ctx, "trusted_dir", None), *getattr(ctx, "checkout_roots", [])])]


def report_runner(ctx, files, params):
    """Default runner: read the report a trusted CI job wrote outside the checkout (params report_path). Returns (mutants, killed, info); info holds mutable_lines / non_mutable_lines when the report has them."""
    committed = [p for p in getattr(ctx, "tree", []) if p.split("/")[-1] == COMMITTED_REPORT]
    if committed or ctx.read(COMMITTED_REPORT) is not None:
        raise ToolMissing(f"the PR commits a mutation report ({', '.join(committed) or COMMITTED_REPORT}); a report the PR wrote about itself "
                          "is not evidence. Remove it; a separate CI job writes the report outside the checkout and the trusted config names its path")
    path = params.get("report_path")
    if not isinstance(path, str) or not path:
        raise ToolMissing(f"{len(files)} changed Python files but no CI report: a separate trusted CI job must run the mutation tool on the changed "
                          "lines, upload the report, and the trusted config (params report_path, absolute) must name where the judging job downloaded it")
    if not os.path.isabs(path):
        raise ToolMissing(f"the report path {path!r} is not absolute; use an absolute path outside the checkout")
    if os.path.islink(path):
        raise ToolMissing(f"the report {path} is a symlink; point report_path at the real file outside the checkout")
    if any(_inside(path, r) for r in _checkout_roots(ctx)):
        raise ToolMissing(f"the report {path} is inside the checkout, where the PR could have written it; write it outside the checkout")
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError) as e:
        raise ToolMissing(f"cannot read the CI mutation report {path} ({type(e).__name__}); did the CI job run before the checks (needs: ordering)?") from e
    shape = f'{{"scope": "changed-lines", "head_sha": "<sha>", "files": [...], "mutants": N, "killed": K}}'
    try:
        data = json.loads(text)
        mutants, killed, scope = data["mutants"], data["killed"], data.get("scope")
        sha, covered = data.get("head_sha"), data.get("files")
        extra = {k: data[k] for k in ("mutable_lines", "non_mutable_lines", "total_candidates", "capped", "error") if k in data}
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
    _check_info(extra, path)
    return mutants, killed, extra


def _check_info(info, where):
    """Validate the extra fields of a report or of an injected runner's info. Any `error` key fails, whatever its value."""
    if not isinstance(info, dict):
        raise ToolMissing(f"{where} gave extra info that is not an object ({type(info).__name__})")
    if "error" in info:
        raise ToolMissing(f"the mutation tool reported an error: {str(info['error'])[:200]}")
    for k in ("mutable_lines", "non_mutable_lines", "total_candidates"):
        if k in info and not _count(info[k]):
            raise ToolMissing(f"{where} has an invalid {k} ({info[k]!r}); it must be a whole number, 0 or more")
    if "capped" in info and not isinstance(info["capped"], bool):
        raise ToolMissing(f"{where} has an invalid capped ({info['capped']!r}); it must be true or false")


def _count(n):
    return isinstance(n, int) and not isinstance(n, bool) and n >= 0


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
        self._runner = runner  # runner(ctx, files, params) -> (mutants, killed) or (mutants, killed, info dict); raises ToolMissing

    def run(self, ctx):
        params = ctx.config.params(self.id)
        if params.get("enabled") is not True:
            return Result(self.id, Status.SKIP, ("build.mutation is not enabled: set params enabled: true in the trusted .botvaerk/config.json "
                                                  "once a separate CI job produces the mutation report (see toolkit/README.md)",))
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
            mutants, killed, *rest = self._runner(ctx, files, params)
            info = rest[0] if rest else {}
            _check_info(info, "the mutation runner")
        except ToolMissing as e:
            return Result(self.id, Status.FAIL, (str(e),), f"{len(files)} changed Python files")
        if mutants == 0:
            if info.get("capped"):
                return Result(self.id, Status.FAIL, ("the report says the run was capped but generated no mutants; the two contradict each other",),
                              f"{len(files)} changed Python files")
            mutable = info.get("mutable_lines")
            if mutable == 0 and not info.get("total_candidates"):
                n = info.get("non_mutable_lines")
                count = f"{n} lines, " if _count(n) else ""
                return Result(self.id, Status.PASS, evidence=f"no mutable lines changed: the tool has no mutation operator for any changed line ({count}{len(files)} files)")
            why = ("the report does not say whether the changed lines are mutable (needs mutable_lines)" if mutable is None
                   else f"{mutable} changed lines are lines the tool can mutate but it generated no mutants" if mutable
                   else "the report says no changed line is mutable but lists mutation candidates")
            return Result(self.id, Status.FAIL, (f"no mutants were generated for the changed lines: {why}; the tool did not run on them",),
                          f"{len(files)} changed Python files")
        score = 100 * killed / mutants
        evidence = f"{killed}/{mutants} mutants killed = {score:.1f}%, threshold {threshold}%, {len(files)} files"
        if score < threshold:
            return Result(self.id, Status.FAIL, (f"mutation score {score:.1f}% on changed lines is below {threshold}%; "
                                                 f"{mutants - killed} mutants survived, add tests that fail when the code is wrong",), evidence)
        return Result(self.id, Status.PASS, evidence=evidence)


CHECKS = [Mutation()]
