"""Context files (*.md) must not use deprecated phrases or point at paths that no longer exist.

Params:
  deprecated_phrases: list of "phrase" or {"phrase", "reason", "ignore_paths": [globs]};
    case-insensitive substring match, reported as file:line. No phrases = this rule passes.
  ignore_paths: globs of .md files skipped by both rules.
  ignore_targets: globs of path targets the dead-path rule does not check.
A line containing `lint:allow` (for example in an HTML comment) is exempt from both rules.
Dead paths: backticked repo paths (resolved from the repo root, counted only when their first
segment is a top-level entry of the tree) and relative markdown link targets (resolved from the
file's directory). Fenced code blocks are skipped for this rule.
"""
import fnmatch
import posixpath
import re
from urllib.parse import unquote

from ..api import Result, Status

CAP = 50
ALLOW = "lint:allow"
FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
CODE = re.compile(r"(`+)(.+?)(?<!`)\1(?!`)")
LINK = re.compile(r"\]\(\s*<?([^)\s>]+)>?(?:\s+(?:\"[^\"]*\"|'[^']*'))?\s*\)")
SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
BAD = set("<>{}*$|()[]=,;'\"\\")
LINENO = re.compile(r":\d+(?:[-:]\d+)*$")


def _match(path, globs):
    return any(fnmatch.fnmatchcase(path, g) for g in globs)


def _phrases(raw):
    out = []
    for e in raw or []:
        if isinstance(e, str) and e:
            out.append((e, "", []))
        elif isinstance(e, dict) and isinstance(e.get("phrase"), str) and e["phrase"]:
            out.append((e["phrase"], e.get("reason") or "", list(e.get("ignore_paths") or [])))
    return out


def _clean(tok):
    t = tok.strip().split("#", 1)[0].split("?", 1)[0]
    t = LINENO.sub("", t)
    if t.startswith("./"):
        t = t[2:]
    return t


def _pathlike(t, need_slash=True):
    if not t or (need_slash and "/" not in t) or any(c.isspace() for c in t) or any(c in BAD for c in t):
        return False
    if "://" in t or SCHEME.match(t) or t.startswith(("/", "~", "@")) or ".." in t.split("/"):
        return False
    return True


class ContextLint:
    id = "any.context-lint"
    stage = "any"
    events = frozenset({"weekly", "local"})
    requires = frozenset({"tree"})

    def run(self, ctx):
        tree = list(ctx.tree or [])
        if not tree:
            return Result(self.id, Status.SKIP, ("The repository tree is empty or unavailable, so there is nothing to lint.",), "0 files")
        p = ctx.config.params(self.id)
        skip_files = p.get("ignore_paths") or []
        skip_targets = p.get("ignore_targets") or []
        phrases = _phrases(p.get("deprecated_phrases"))
        files = set(tree)
        dirs = set()
        for f in tree:
            parts = f.split("/")
            for i in range(1, len(parts)):
                dirs.add("/".join(parts[:i]))
        tops = {f.split("/")[0] for f in tree}
        docs = [f for f in tree if f.endswith(".md") and not _match(f, skip_files)]
        findings = []

        def exists(path):
            return path in files or path in dirs

        for doc in docs:
            text = ctx.read(doc)
            if text is None:
                continue
            fence = None
            seen = set()
            for n, line in enumerate(text.splitlines(), 1):
                m = FENCE.match(line)
                if m:
                    mark = m.group(1)
                    if fence is None:
                        fence = mark[0] * len(mark)
                    elif mark[0] == fence[0] and len(mark) >= len(fence):
                        fence = None
                    in_fence_line = True
                else:
                    in_fence_line = False
                if ALLOW in line:
                    continue
                low = line.lower()
                for phrase, reason, ign in phrases:
                    if phrase.lower() in low and not _match(doc, ign):
                        why = f" ({reason})" if reason else ""
                        findings.append(f"{doc}:{n} uses the deprecated phrase '{phrase}'{why}; reword it, or add `<!-- lint:allow -->` on that line if it is intentional.")
                if fence is not None or in_fence_line:
                    continue
                cands = []
                for cm in CODE.finditer(line):
                    t = _clean(cm.group(2))
                    if _pathlike(t) and t.rstrip("/").split("/")[0] in tops:
                        cands.append((cm.group(2).strip(), t.rstrip("/")))
                for lm in LINK.finditer(line):
                    raw = lm.group(1)
                    if raw.startswith("#") or SCHEME.match(raw):
                        continue
                    t = _clean(unquote(raw))
                    if not t or not _pathlike(t, need_slash=False):
                        continue
                    t = t.rstrip("/")
                    full = posixpath.normpath(posixpath.join(posixpath.dirname(doc), t))
                    if full.startswith("..") or full == ".":
                        continue
                    cands.append((raw, full))
                for shown, full in cands:
                    if (shown, full) in seen:
                        continue
                    seen.add((shown, full))
                    if exists(full) or _match(full, skip_targets) or _match(shown, skip_targets):
                        continue
                    findings.append(f"{doc}:{n} refers to '{shown}' which does not exist in the repository; fix or remove the reference, or add its glob to ignore_targets.")
        ev = f"{len(docs)} markdown files, {len(findings)} findings"
        if not findings:
            return Result(self.id, Status.PASS, evidence=ev)
        if len(findings) > CAP:
            extra = len(findings) - (CAP - 1)
            findings = findings[:CAP - 1] + [f"and {extra} more findings; fix the ones above and run the check again."]
        return Result(self.id, Status.FAIL, tuple(findings), ev)


CHECKS = [ContextLint()]
