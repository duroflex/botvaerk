"""Mutation testing of the Python lines a PR changed, stdlib only; writes the report the `build.mutation` check reads.

    python3 toolkit/botvaerk_mutate.py --base <sha> --head <sha> --out /abs/path/report.json [--repo .] [--test-cmd CMD]

The changed non-test code files (the judge's own rules) are mutated, one change per mutant, only where a node overlaps a
changed line (for if/while, the condition only), in a throwaway clone of the repo at head. A mutant is the original file with only the
mutated text replaced: shebang, comments and layout stay. CMD (default
`python3 -m unittest discover`, run without a shell from the clone's root; `{file}` = the mutated file, so a project can
pick tests per file) must pass on the unmutated head; a mutant is killed when it fails or times out.

Operators: comparison flip and boundary, int constant in a comparison +-1, and/or, + and -, * and / (`//` becomes `*`),
augmented assignment (`+=` and the like), other number constants +1, True/False, `return x` to `return None`, negate an
if/while/ternary condition, remove `not`.

String constants have no operator, on purpose: most are messages, keys, help text and docstrings, where a changed text
is either equivalent or caught only by a test that repeats the wording, so the score would drop without showing a weak
test. A line with nothing but a string change counts in `non_mutable_lines`; tests and QA judge it.

`mutable_lines` / `non_mutable_lines` count the changed lines by the same rule that generates the mutants. A changed file
that cannot be read, parsed or mutated in place puts an `error` in the report, which the judge FAILs. `--max-mutants` and `--max-seconds`
cap the run; `capped` and `total_candidates` then say so. Run this tool from the BASE commit in CI, never the PR's copy.

Exit codes: 0 report written, 2 usage or git error, 3 the tests are red on the unmutated head (no report).
"""
import argparse
import ast
import copy
import hashlib
import io
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import tokenize
from types import SimpleNamespace

from botvaerk_checks.checks.build_mutation import _is_code, is_test_path

HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
NO_TESTS = re.compile(r"^Ran 0 tests? in ", re.M)
DEFAULT_TEST_CMD = "python3 -m unittest discover"


class UsageError(Exception):
    pass


class BaselineRed(Exception):
    pass


def git(repo, *args):
    p = subprocess.run(["git", "-C", repo, "-c", "core.quotepath=off", *args], capture_output=True)
    if p.returncode:
        raise UsageError(f"git {' '.join(args[:2])} failed: {p.stderr.decode(errors='replace').strip()}")
    return p.stdout.decode(errors="replace")


def _new_lines(diff):
    """{path: changed new line numbers} of a unified diff. A hunk's body is consumed by the line counts in its header, so no
    line of the body is ever read as a header."""
    lines, path, old, new = {}, None, 0, 0
    for line in diff.split("\n"):  # only "\n" ends a diff line
        if old > 0 or new > 0:
            old -= line.startswith(("-", " "))
            new -= line.startswith(("+", " "))
        elif line.startswith("+++ "):
            path = line[6:].rstrip("\t")
        elif path and (m := HUNK.match(line)):
            old, start, new = int(m[1] or 1), int(m[2]), int(m[3] or 1)
            lines.setdefault(path, set()).update(range(start, start + new))
    return lines


def changed_lines(repo, base, head):
    """({path: changed new line numbers} for changed non-test code files, head sha). Deleted files are left out."""
    sha = git(repo, "rev-parse", "--verify", "--quiet", head + "^{commit}").strip()
    spec = [f"{base}...{sha}", "--diff-filter=AMR"]
    names = [n for n in git(repo, "diff", "--name-only", *spec).split("\n") if n]  # also empty new files, renames, modes
    diff = git(repo, "diff", "-U0", "--no-color", "--src-prefix=a/", "--dst-prefix=b/", *spec)
    lines = _new_lines(diff)

    def read(p):
        try:
            return git(repo, "show", f"{sha}:{p}")
        except UsageError:
            return None

    ctx = SimpleNamespace(read=read)
    return {p: lines.get(p, set()) for p in names if not is_test_path(p) and _is_code(ctx, p)}, sha


# ---- mutation operators -------------------------------------------------------------------------------------------------------

FLIP = {ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.Lt: ast.GtE, ast.LtE: ast.Gt, ast.Gt: ast.LtE, ast.GtE: ast.Lt,
        ast.Is: ast.IsNot, ast.IsNot: ast.Is, ast.In: ast.NotIn, ast.NotIn: ast.In}
BOUNDARY = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt}
BINOP = {ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.Div, ast.Div: ast.Mult, ast.FloorDiv: ast.Mult}
AUGOP = {**BINOP, ast.Mod: ast.Mult, ast.Pow: ast.Mult, ast.MatMult: ast.Add, ast.BitOr: ast.BitAnd, ast.BitAnd: ast.BitOr,
         ast.BitXor: ast.BitAnd, ast.LShift: ast.RShift, ast.RShift: ast.LShift}


def _variants(node):
    """[(operator name, callable that mutates `node` in place)] for one node."""
    v = []
    if isinstance(node, ast.Compare):
        for i, op in enumerate(node.ops):
            v.append((f"cmp-flip{i}", lambda n, i=i: n.ops.__setitem__(i, FLIP[type(n.ops[i])]())))
            if type(op) in BOUNDARY:
                v.append((f"cmp-boundary{i}", lambda n, i=i: n.ops.__setitem__(i, BOUNDARY[type(n.ops[i])]())))
        for j, c in enumerate([node.left, *node.comparators]):
            if isinstance(c, ast.Constant) and type(c.value) is int:
                for d in (1, -1):
                    v.append((f"cmp-const{j}{d:+d}", lambda n, j=j, d=d: _shift(n.left if j == 0 else n.comparators[j - 1], d)))
    elif isinstance(node, ast.BoolOp):
        v.append(("boolop", lambda n: setattr(n, "op", ast.Or() if isinstance(n.op, ast.And) else ast.And())))
    elif isinstance(node, ast.BinOp) and type(node.op) in BINOP:
        v.append(("binop", lambda n: setattr(n, "op", BINOP[type(n.op)]())))
    elif isinstance(node, ast.AugAssign):
        v.append(("augassign", lambda n: setattr(n, "op", AUGOP[type(n.op)]())))
    elif isinstance(node, ast.Constant) and isinstance(node.value, bool):
        v.append(("bool-const", lambda n: setattr(n, "value", not n.value)))
    elif isinstance(node, ast.Constant) and type(node.value) in (int, float, complex):
        # a huge float does not change by +1
        v.append(("num-const", lambda n: setattr(n, "value", n.value + 1 if n.value + 1 != n.value else 0)))
    elif isinstance(node, ast.Return) and node.value is not None and not (isinstance(node.value, ast.Constant) and node.value.value is None):
        v.append(("return-none", lambda n: setattr(n, "value", ast.Constant(None))))
    elif isinstance(node, (ast.If, ast.While, ast.IfExp)):
        v.append(("negate-cond", lambda n: setattr(n, "test", ast.UnaryOp(ast.Not(), n.test))))
    elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        v.append(("remove-not", None))  # needs the parent; handled in _apply()
    return v


def _shift(constant, d):
    constant.value += d


def _apply(tree, idx, name):
    nodes = list(ast.walk(tree))
    node = nodes[idx]
    if name != "remove-not":
        dict(_variants(node))[name](node)
        return
    for parent in nodes:
        for field, val in ast.iter_fields(parent):
            if val is node:
                setattr(parent, field, node.operand)
            elif isinstance(val, list):
                val[:] = [node.operand if x is node else x for x in val]


# ---- replacing only the mutated text ------------------------------------------------------------------------------------------

SYMBOL = {ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=", ast.Is: "is",
          ast.IsNot: "is not", ast.In: "in", ast.NotIn: "not in", ast.And: "and", ast.Or: "or", ast.Add: "+", ast.Sub: "-",
          ast.Mult: "*", ast.Div: "/", ast.FloorDiv: "//", ast.Mod: "%", ast.Pow: "**", ast.MatMult: "@", ast.BitOr: "|",
          ast.BitAnd: "&", ast.BitXor: "^", ast.LShift: "<<", ast.RShift: ">>"}
WORD = re.compile(rb"\w")


class _Source:
    """The file as bytes, with ast positions (line, utf-8 column) turned into offsets."""

    def __init__(self, text):
        self.data = text.encode("utf-8")
        self.starts = [0]
        for line in self.data.splitlines(keepends=True):  # bytes: \n, \r\n and \r, as the parser counts lines
            self.starts.append(self.starts[-1] + len(line))

    def span(self, node):
        return self.starts[node.lineno - 1] + node.col_offset, self.starts[node.end_lineno - 1] + node.end_col_offset

    def operator(self, start, end, new):
        """Edits that put `new` where the operator stands between two offsets that hold no other code."""
        gap = re.sub(rb"#[^\r\n]*", lambda m: b" " * len(m[0]), self.data[start:end])
        words = [(start + m.start(), start + m.end()) for m in re.finditer(rb"[^\s()\\]+", gap)]
        if not words:
            raise ValueError("no operator found")
        return [(*words[0], new), *((a, b, "") for a, b in words[1:])]

    def apply(self, edits):
        out, done = [], 0
        for start, end, new in sorted(edits, key=lambda e: e[:2]):
            new = new.encode("utf-8")
            if new and WORD.match(new[:1]) and WORD.match(self.data[start - 1:start]):
                new = b" " + new  # `return-x` must not become `returnNone`
            if new and WORD.match(new[-1:]) and WORD.match(self.data[end:end + 1]):
                new += b" "
            out += [self.data[done:start], new]
            done = end
        return b"".join([*out, self.data[done:]]).decode("utf-8")


def _none_for(removed):
    """`None` in place of an expression; one that spans lines keeps its line count and its comments."""
    if b"\n" not in removed:
        return "None"
    comments = {t.start[0]: t.string for t in tokenize.tokenize(io.BytesIO(b"(" + removed + b")").readline)
                if t.type == tokenize.COMMENT}
    rows = range(1, removed.count(b"\n") + 1)
    return "(None" + "".join(f"{'  ' + comments[r] if r in comments else ''}\n" for r in rows) + ")"


def _candidates(src, node, name, new):
    """Edit lists for one mutant, the plainest first; `node` is the original node, `new` the same node after mutation."""
    start, end = src.span(node)
    if name.startswith("cmp-const"):
        j = int(re.match(r"cmp-const(\d+)", name)[1])
        old, mutated = ([n.left, *n.comparators][j] for n in (node, new))
        yield [(*src.span(old), repr(mutated.value))]
    elif name.startswith("cmp-"):
        i = int(re.search(r"\d+$", name)[0])
        operands = [node.left, *node.comparators]
        yield src.operator(src.span(operands[i])[1], src.span(operands[i + 1])[0], SYMBOL[type(new.ops[i])])
    elif name == "boolop":
        edits = [e for a, b in zip(node.values, node.values[1:])
                 for e in src.operator(src.span(a)[1], src.span(b)[0], SYMBOL[type(new.op)])]
        yield edits
        for inner in [node], [node, *(v for v in node.values if isinstance(v, ast.BoolOp))], [node, *node.values]:
            yield edits + [e for n in inner for a, b in [src.span(n)] for e in ((a, a, "("), (b, b, ")"))]
    elif name in ("binop", "augassign"):
        left, right = (node.left, node.right) if name == "binop" else (node.target, node.value)
        symbol = SYMBOL[type(new.op)] + ("=" if name == "augassign" else "")
        yield src.operator(src.span(left)[1], src.span(right)[0], symbol)
    elif name in ("bool-const", "num-const"):
        yield [(start, end, repr(new.value))]
    elif name == "return-none":
        a, b = src.span(node.value)
        yield [(a, b, _none_for(src.data[a:b]))]
    elif name == "negate-cond":
        a, b = src.span(node.test)
        yield [(a, a, "not ")]
        yield [(a, a, "not ("), (b, b, ")")]
    elif name == "remove-not":
        operand = src.span(node.operand)[0]
        (a, b, _), = src.operator(start, operand, "")
        while src.data[b:b + 1] in (b" ", b"\t"):
            b += 1
        yield [(a, b, "")]


def _splice(src, node, name, new, expected):
    """The original text with one mutation, checked to parse to the mutated tree; None when that cannot be done."""
    try:
        for edits in _candidates(src, node, name, new):
            text = src.apply(edits)
            try:
                if ast.unparse(ast.parse(text)) == expected:
                    return text
            except (SyntaxError, ValueError):
                pass
    except (ValueError, SyntaxError, tokenize.TokenError):
        pass
    return None


def _sites(tree, lines):
    """(index, node, changed lines it spans, variants) for each mutable node: the one rule for the line counts and the mutants."""
    for idx, node in enumerate(ast.walk(tree)):
        first = getattr(node, "lineno", None)
        if first is None:
            continue
        part = node.test if isinstance(node, (ast.If, ast.While)) else node  # a compound statement's condition, not its body
        hit = {n for n in lines if first <= n <= part.end_lineno}
        if hit and (variants := _variants(node)):
            yield idx, node, hit, variants


def analyse(path, source, lines):
    """(mutable changed lines, [{"file", "line", "op", "idx", "source"}] one per distinct mutated source)."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError) as e:
        raise UsageError(f"{path} cannot be parsed ({getattr(e, 'msg', None) or e}); fix the syntax before mutation testing")
    seen, mutable, out, src = {ast.unparse(tree)}, set(), [], _Source(source)
    for idx, node, hit, variants in _sites(tree, lines):
        mutable |= hit
        for name, _ in variants:
            t = copy.deepcopy(tree)
            new = list(ast.walk(t))[idx]
            _apply(t, idx, name)
            # through the parser once more: the form any source text of this mutant has (`-1` is a unary minus there)
            expected = ast.unparse(ast.parse(ast.unparse(ast.fix_missing_locations(t))))
            if expected not in seen:
                seen.add(expected)
                text = _splice(src, node, name, new, expected)
                if text is None:
                    raise UsageError(f"line {node.lineno}: cannot apply {name} by replacing only the mutated text")
                out.append({"file": path, "line": node.lineno, "op": name, "idx": idx, "source": text})
    return mutable, out


# ---- running ------------------------------------------------------------------------------------------------------------------

def run_tests(cmd, cwd, timeout):
    """(returncode or None on timeout, output tail). Kills the whole process group on timeout; "Ran 0 tests" is never green."""
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    try:
        p = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
                             start_new_session=True)
    except OSError as e:
        raise UsageError(f"cannot run the test command: {e}")
    try:
        out, _ = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        p.communicate()
        return None, "timeout"
    return 5 if p.returncode == 0 and NO_TESTS.search(out) else p.returncode, out[-1500:]


def mutation_run(repo, base, head, test_cmd=DEFAULT_TEST_CMD, max_mutants=150, max_seconds=1500, log=print):
    """The report dict. Raises UsageError for bad input, BaselineRed when the unmutated tests fail."""
    lines, sha = changed_lines(repo, base, head)
    report = {"scope": "changed-lines", "head_sha": sha, "files": sorted(lines), "mutants": 0, "killed": 0,
              "total_candidates": 0, "capped": False, "survivors": []}
    with tempfile.TemporaryDirectory(prefix="mutation-") as tmp:
        root = os.path.join(tmp, "copy")
        git(".", "clone", "-q", "--shared", "--no-checkout", os.path.abspath(repo), root)
        git(root, "fetch", "-q", os.path.abspath(repo), "+refs/remotes/*:refs/remotes/*")  # some tests read origin/*
        git(root, "checkout", "-q", "--detach", sha)
        mutable = non_mutable = 0
        candidates, errors = [], []
        for path in report["files"]:
            if not lines[path]:
                continue
            try:
                with open(os.path.join(root, path), encoding="utf-8", newline="") as f:
                    hit, mutants = analyse(path, f.read(), lines[path])
            except (UsageError, OSError, UnicodeDecodeError) as e:  # never a silent zero: the report says it failed
                errors.append(f"{path}: {e}")
                continue
            mutable += len(hit)
            non_mutable += len(lines[path] - hit)
            candidates += mutants
        if errors:
            return dict(report, error="; ".join(errors))
        # deterministic sample, unbiased by position
        candidates.sort(key=lambda m: hashlib.sha1(f"{m['file']}:{m['line']}:{m['op']}:{m['idx']}".encode()).hexdigest())
        report.update(total_candidates=len(candidates), capped=len(candidates) > max_mutants,
                      mutable_lines=mutable, non_mutable_lines=non_mutable)
        deadline = time.monotonic() + max_seconds  # baselines and mutants together
        baseline = {}  # command -> seconds on the unmutated head
        for m in candidates[:max_mutants]:
            cmd = tuple(a.replace("{file}", m["file"]) for a in shlex.split(test_cmd))
            if cmd not in baseline:
                start = time.monotonic()
                code, tail = run_tests(cmd, root, max(1, deadline - start))
                if code != 0:
                    raise BaselineRed(f"the tests are red on the UNMUTATED head {sha[:12]} ({' '.join(cmd)}): "
                                      f"{'timeout' if code is None else 'exit ' + str(code)}\n{tail}")
                baseline[cmd] = time.monotonic() - start
                log(f"baseline green in {baseline[cmd]:.1f}s: {' '.join(cmd)}")
            limit, left = max(10, 5 * baseline[cmd]), deadline - time.monotonic()
            code = None
            if left > 0:
                target = os.path.join(root, m["file"])
                with open(target, "rb") as f:
                    original = f.read()
                try:
                    with open(target, "w", encoding="utf-8", newline="") as f:
                        f.write(m["source"])
                    code, _ = run_tests(cmd, root, min(limit, left))
                finally:
                    with open(target, "wb") as f:
                        f.write(original)
            if code is None and left < limit:  # cut off by the time cap: not tested, never a kill
                report["capped"] = True
                log(f"time cap {max_seconds}s reached after {report['mutants']} mutants")
                break
            report["mutants"] += 1
            if code == 0:
                report["survivors"].append(f"{m['file']}:{m['line']} {m['op']}")
            else:
                report["killed"] += 1
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--base", required=True)
    ap.add_argument("--head", required=True)
    ap.add_argument("--out", required=True, help="absolute path of the report (outside the checkout)")
    ap.add_argument("--repo", default=".")
    ap.add_argument("--test-cmd", default=DEFAULT_TEST_CMD, help="run from the repo root; {file} = the mutated file")
    ap.add_argument("--max-mutants", type=int, default=150)
    ap.add_argument("--max-seconds", type=int, default=1500)
    args = ap.parse_args(argv)
    if not os.path.isabs(args.out):
        print("botvaerk_mutate: --out must be an absolute path", file=sys.stderr)
        return 2
    try:
        report = mutation_run(args.repo, args.base, args.head, args.test_cmd, args.max_mutants, args.max_seconds,
                              log=lambda s: print("botvaerk_mutate:", s))
    except (UsageError, BaselineRed) as e:
        print(f"botvaerk_mutate: {e}", file=sys.stderr)
        return 3 if isinstance(e, BaselineRed) else 2
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=1)
        f.write("\n")
    sampled = f" (SAMPLED from {report['total_candidates']} candidates)" if report["capped"] else ""
    print(f"botvaerk_mutate: {report['killed']}/{report['mutants']} mutants killed on {len(report['files'])} changed file(s)"
          f"{sampled} -> {args.out}")
    for s in report["survivors"]:
        print(f"botvaerk_mutate: survived {s}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
