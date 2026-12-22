"""Find the pipes in a shell script whose failure is lost (#404): `cmd | tee|head|grep` without pipefail.

A small reader of sh/bash, not a parser of the whole language: words, quotes, comments, heredocs, groups, `$( )`, `if`, `case`
and `[[ ]]`. Where it is unsure it says nothing. No network, no files.
"""
import re

SINKS = {"tee", "head", "grep", "egrep", "fgrep"}
_SOURCES = {"echo", "printf", "yes", "true", ":"}  # first command of a pipe: nothing to lose
_FILTERS = SINKS | _SOURCES | {"tr", "sed", "awk", "cut", "sort", "uniq", "tail", "wc"}  # harmless between a source and a sink
_WRAPPERS = {"sudo", "env", "command", "time", "nice", "nohup", "stdbuf"}
_OPENERS = {"if", "elif", "while", "until"}
_KEYWORDS = _OPENERS | {"then", "else", "do", "fi", "done", "!", "time"}
_ASSIGN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\+?=")
_EXPRESSION = re.compile(r"\$\{\{(?:'[^']*'|[^'}]|\}(?!\}))*\}\}")
_OPS = ("<<<", "<<-", "&>>", ";;&", "&&", "||", ";;", ";&", "|&", "<<", ">>", ">&", "<&", "&>", ">|", "<>",
        "|", ";", "&", "(", ")", "<", ">", "\n")
_REDIRECTS = {"<<<", "&>>", ">>", ">&", "<&", "&>", ">|", "<>", "<", ">"}


class _Unreadable(ValueError):
    pass


def _closing(s, i, close):
    """Index of the `close` that ends the `(`, `{` or backtick opened just before `i`."""
    opener = {")": "(", "}": "{"}.get(close)
    depth = 0
    while i < len(s):
        ch = s[i]
        if ch == "\\":
            i += 1
        elif ch == close and depth == 0:
            return i
        elif ch == close:
            depth -= 1
        elif ch == opener:
            depth += 1
        elif ch in "'\"":
            i = s.find("'", i + 1) if ch == "'" else _closing(s, i + 1, '"')
            if i < 0:
                break
        elif ch == "#" and close == ")" and s[i - 1].isspace():
            i = s.find("\n", i)
            if i < 0:
                break
            continue
        i += 1
    raise _Unreadable(f"no closing {close}")


def _tokens(s):
    """[(is_op, text, substituted scripts)]"""
    out, word, subs, heredocs = [], [], [], []
    i, started = 0, False

    def flush():
        nonlocal started
        if started:
            text = "".join(word)
            if out and out[-1][1] in ("<<", "<<-") and out[-1][0]:
                heredocs.append((text, out[-1][1] == "<<-"))
            out.append((False, text, tuple(subs)))
        word.clear()
        subs.clear()
        started = False

    def substitution(i):
        """Read `$(..)`, `${..}`, `$((..))` or a backtick at i; return the index after it (i when there is none)."""
        if s.startswith("$((", i):
            end = _closing(s, i + 2, ")")
        elif s.startswith("$(", i):
            end = _closing(s, i + 2, ")")
            subs.append(s[i + 2:end])
        elif s.startswith("${", i):
            end = _closing(s, i + 2, "}")
        elif s[i] == "`":
            end = _closing(s, i + 1, "`")
            subs.append(s[i + 1:end])
        else:
            return i
        word.append("$")
        return end + 1

    while i < len(s):
        ch = s[i]
        if ch == "\\":
            if s[i + 1:i + 2] != "\n":
                word.append(s[i + 1:i + 2])
                started = True
            i += 2
        elif ch == "'":
            end = s.find("'", i + 1)
            if end < 0:
                raise _Unreadable("no closing quote")
            word.append(s[i + 1:end])
            started, i = True, end + 1
        elif ch == '"':
            started = True
            i += 1
            while i < len(s) and s[i] != '"':
                if s[i] == "\\":
                    word.append(s[i + 1:i + 2])
                    i += 2
                    continue
                after = substitution(i)
                if after == i:
                    word.append(s[i])
                    after = i + 1
                i = after
            if i >= len(s):
                raise _Unreadable("no closing quote")
            i += 1
        elif ch in "$`" and (s[i:i + 2] in ("$(", "${") or ch == "`"):
            started, i = True, substitution(i)
        elif ch in " \t\r":
            flush()
            i += 1
        elif ch == "#" and not started:
            end = s.find("\n", i)
            i = len(s) if end < 0 else end
        else:
            op = next((o for o in _OPS if s.startswith(o, i)), None)
            if op is None:
                word.append(ch)
                started = True
                i += 1
                continue
            flush()
            out.append((True, op, ()))
            i += len(op)
            if op == "\n":
                for end_word, tabs in heredocs:
                    while i < len(s):
                        end = s.find("\n", i)
                        end = len(s) if end < 0 else end
                        line, i = s[i:end], end + 1
                        if (line.lstrip("\t") if tabs else line) == end_word:
                            break
                heredocs.clear()
    flush()
    return out


def _command(words):
    """(name, arguments) of a simple command: assignments and wrappers like `sudo` skipped, the path dropped."""
    rest = list(words)
    while rest and (_ASSIGN.match(rest[0]) or rest[0].rsplit("/", 1)[-1] in _WRAPPERS
                    or (rest[0].startswith("-") and len(rest) < len(words))):
        rest.pop(0)
    return (rest[0].rsplit("/", 1)[-1], rest[1:]) if rest else ("", [])


def _sets_pipefail(args):
    """True/False when `set <args>` turns pipefail on/off, else None."""
    result = None
    for flag, value in zip(args, args[1:]):
        if value == "pipefail" and re.fullmatch(r"[-+][A-Za-z]*o", flag):
            result = flag[0] == "-"
    return result


class _Frame:
    def __init__(self, opener="", pipefail=False):
        self.opener, self.saved = opener, pipefail
        self.words, self.group, self.stages = [], None, []
        self.names, self.condition = set(), False


def _scan(script, pipefail, found):
    tokens = _tokens(script)
    stack = [_Frame()]
    case_depth, pattern, test = 0, False, None

    def end_stage():
        f = stack[-1]
        if f.group is not None:
            f.stages.append(("", [], f.group))
        elif f.words:
            name, args = _command(f.words)
            f.names.add(name)
            f.stages.append((name, args, None))
        f.words, f.group = [], None

    def end_pipeline(op="", following=""):
        nonlocal pipefail
        end_stage()
        f = stack[-1]
        stages, f.stages = f.stages, []
        if len(stages) == 1 and stages[0][0] == "set":
            changed = _sets_pipefail(stages[0][1])
            pipefail = pipefail if changed is None else changed
        if pipefail or len(stages) < 2 or (op == "||" and following in ("true", ":")):
            return
        sinks = [n for n, (name, _, _) in enumerate(stages) if n and name in SINKS]
        if not sinks:
            return
        name, args, _ = stages[sinks[-1]]
        first_name, _, group = stages[0]
        harmless = bool(group) and group <= _SOURCES if group is not None else first_name in _SOURCES
        harmless = harmless and all(n in _FILTERS for n, _, _ in stages[1:sinks[-1]])
        if harmless:
            return
        if sinks[-1] == len(stages) - 1 and name.endswith("grep"):  # grep's answer is the question being asked
            quiet = any(a in ("--quiet", "--silent") or re.fullmatch(r"-[A-Za-z]*q[A-Za-z]*", a) for a in args)
            if f.condition or (quiet and op in ("&&", "||")):
                return
        source = first_name or "a group of commands"
        found.append(f"`{source} | {name}`")

    for n, (is_op, text, subs) in enumerate(tokens):
        f = stack[-1]
        for sub in subs:
            _scan(sub, pipefail, found)
        if test is not None:  # inside [[ ]]: `|`, `(` and friends are not shell operators
            test = None if text == "]]" else test
            continue
        if pattern:  # a case pattern: `a|b)` is no pipe
            if text == ")":
                pattern = False
            elif text == "esac":
                pattern, case_depth = False, case_depth - 1
            continue
        if not is_op:
            if not f.words and f.group is None:
                if text in _KEYWORDS:
                    if text in _OPENERS:
                        f.condition = True
                    elif text in ("then", "do"):
                        f.condition = False
                    continue
                if text == "{":
                    stack.append(_Frame("{", pipefail))
                    continue
                if text == "}" and f.opener == "{":
                    end_pipeline()
                    names = stack.pop().names
                    stack[-1].group = names
                    stack[-1].names |= names
                    continue
                if text == "[[":
                    f.words.append(text)
                    test = True
                    continue
                if text == "esac" and case_depth:
                    case_depth -= 1
                    continue
            if text == "in" and f.words[:1] == ["case"]:
                f.words, pattern, case_depth = [], True, case_depth + 1
                continue
            if f.group is None:  # words after a group are redirections
                f.words.append(text)
            continue
        if text in _REDIRECTS or text in ("<<", "<<-"):
            continue
        if text in ("|", "|&"):
            end_stage()
        elif text == "(":
            if f.words and tokens[n + 1:n + 2] and tokens[n + 1][1] == ")":
                f.words = []  # a function definition, `name()`
                continue
            stack.append(_Frame("(", pipefail))
        elif text == ")":
            if f.opener != "(":
                continue
            end_pipeline()
            inner = stack.pop()
            pipefail = inner.saved  # a subshell keeps its `set` to itself
            stack[-1].group = inner.names
            stack[-1].names |= inner.names
        elif text == "\n":
            after = next((t for _, t, _ in tokens[n + 1:] if t != "\n"), "")
            if (f.words or f.group is not None) and after not in ("|", "|&"):  # else the pipe or list goes on
                end_pipeline()
        else:
            following = next((t for _, t, _ in tokens[n + 1:] if t != "\n"), "")
            end_pipeline(text, following)
            if text in (";;", ";&", ";;&") and case_depth:
                pattern = True
    while stack:
        end_pipeline()
        stack.pop()


def lost_failures(script, pipefail=False):
    """["`<command> | <tee|head|grep>`", ...] for the pipes whose first failure the step never sees. [] when unsure."""
    if "PIPESTATUS" in script:
        return []
    found = []
    try:
        _scan(_EXPRESSION.sub("X", script), pipefail, found)
    except (_Unreadable, RecursionError):
        return []
    return found
