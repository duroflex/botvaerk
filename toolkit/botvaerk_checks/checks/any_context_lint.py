"""Context files (*.md) must not use deprecated phrases or point at paths that no longer exist.

Params:
  deprecated_phrases: list of "phrase" or {"phrase", "reason", "ignore_paths": [globs]};
    case-insensitive substring match, reported as file:line. No phrases = this rule passes.
  ignore_paths: globs of .md files skipped by both rules.
  ignore_targets: globs of path targets the dead-path rule does not check.
A line containing `lint:allow` (for example in an HTML comment) is exempt from both rules.
Dead paths: backticked repo paths (resolved from the repo root, counted only when their first
segment is a top-level entry of the tree) and relative markdown link targets (resolved from the
file's directory, `../` allowed; escaping the repo root is a finding). A backticked path is alive if it
exists from the repo root or from the doc's directory. Reference definitions (`[r]: target`) and
`href`/`src` attributes are checked like links; inline code and fenced or 4-space indented code
blocks are skipped. Params of the wrong shape (not a list, null entries) are reported as findings.
"""
import fnmatch
import posixpath
import re
from urllib.parse import unquote

from ..api import Result, Status

CAP = 50
ALLOW = "lint:allow"
FENCE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
LISTITEM = re.compile(r"^\s*(?:[-*+]|\d{1,9}[.)])\s")
REFDEF = re.compile(r"^\s{0,3}\[(?!\^)[^\]]+\]:\s*<?([^\s>]+)>?")
HTMLREF = re.compile(r"""\b(?:href|src)\s*=\s*["']([^"']+)["']""", re.I)
CODELINK = re.compile(r"^\s*\[[^\]]*\]\([^)]*\)\s*$")
CODE = re.compile(r"(`+)(.+?)(?<!`)\1(?!`)")
LINK = re.compile(r"\]\(\s*<?([^)\s>]+)>?(?:\s+(?:\"[^\"]*\"|'[^']*'))?\s*\)")
SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
BAD = set("<>{}*$|()[]=,;'\"\\")
LINENO = re.compile(r":\d+(?:[-:]\d+)*$")


def _match(path, globs):
    return any(fnmatch.fnmatchcase(path, g) for g in globs)


def _list(p, key, findings):
    """Return a list param as a list of non-null entries; shape problems become findings."""
    v = p.get(key)
    if v is None:
        return []
    if not isinstance(v, list):
        findings.append(f"Config param '{key}' must be a list, not {type(v).__name__}; it was ignored, fix the configuration.")
        return []
    if any(e is None for e in v):
        findings.append(f"Config param '{key}' has null entries; they were ignored, remove them from the configuration.")
    return [e for e in v if e is not None]


def _globs(p, key, findings):
    out = []
    for e in _list(p, key, findings):
        if isinstance(e, str):
            out.append(e)
        else:
            findings.append(f"Config param '{key}' has an entry that is not a string ({type(e).__name__}); it was ignored.")
    return out


def _phrases(p, findings):
    out = []
    for e in _list(p, "deprecated_phrases", findings):
        if isinstance(e, str) and e:
            out.append((e, "", []))
        elif isinstance(e, dict) and isinstance(e.get("phrase"), str) and e["phrase"]:
            ign = e.get("ignore_paths")
            if ign is None:
                ign = []
            if not isinstance(ign, list) or not all(isinstance(g, str) for g in ign):
                findings.append(f"Config param 'deprecated_phrases' entry '{e['phrase']}' has ignore_paths that is not a list of strings; it was ignored.")
                ign = []
            out.append((e["phrase"], e.get("reason") or "", ign))
        elif e != "":
            findings.append("Config param 'deprecated_phrases' has an entry that is neither a string nor an object with a 'phrase'; it was ignored.")
    return out


def _clean(tok):
    t = tok.strip().split("#", 1)[0].split("?", 1)[0]
    t = LINENO.sub("", t)
    if t.startswith("./"):
        t = t[2:]
    return t


def _pathlike(t, need_slash=True, dotdot=False):
    if not t or (need_slash and "/" not in t) or any(c.isspace() for c in t) or any(c in BAD for c in t):
        return False
    if "://" in t or SCHEME.match(t) or t.startswith(("/", "~", "@")):
        return False
    if not dotdot and ".." in t.split("/"):
        return False
    return True


class ContextLint:
    id = "any.context-lint"
    stage = "any"
    owner = "flow"
    events = frozenset({"weekly", "local"})
    requires = frozenset({"tree"})

    def run(self, ctx):
        tree = list(ctx.tree or [])
        if not tree:
            return Result(self.id, Status.SKIP, ("The repository tree is empty or unavailable, so there is nothing to lint.",), "0 files")
        p = ctx.config.params(self.id)
        findings = []
        skip_files = _globs(p, "ignore_paths", findings)
        skip_targets = _globs(p, "ignore_targets", findings)
        phrases = _phrases(p, findings)
        files = set(tree)
        dirs = set()
        for f in tree:
            parts = f.split("/")
            for i in range(1, len(parts)):
                dirs.add("/".join(parts[:i]))
        tops = {f.split("/")[0] for f in tree}
        docs = [f for f in tree if f.endswith(".md") and not _match(f, skip_files)]

        def exists(path):
            return path in files or path in dirs

        for doc in docs:
            text = ctx.read(doc)
            if text is None:
                continue
            base = posixpath.dirname(doc)
            fence = None
            seen = set()
            prev_blank = True
            in_list = False
            in_icode = False
            for n, line in enumerate(text.splitlines(), 1):
                skip = False
                m = FENCE.match(line)
                if fence is not None:
                    skip = True
                    if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not m.group(2).strip():
                        fence = None
                elif m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
                    fence = m.group(1)
                    skip = True
                else:
                    blank = not line.strip()
                    indented = line.startswith(("    ", "\t"))
                    if in_icode and (indented or blank):
                        skip = True
                    elif indented and prev_blank and not in_list:
                        in_icode = skip = True
                    else:
                        in_icode = False
                        if LISTITEM.match(line):
                            in_list = True
                        elif not blank and not indented:
                            in_list = False
                    prev_blank = blank
                if fence is not None:
                    prev_blank = False
                if ALLOW in line:
                    continue
                low = line.lower()
                for phrase, reason, ign in phrases:
                    if phrase.lower() in low and not _match(doc, ign):
                        why = f" ({reason})" if reason else ""
                        findings.append(f"{doc}:{n} uses the deprecated phrase '{phrase}'{why}; reword it, or add `<!-- lint:allow -->` on that line if it is intentional.")
                if skip:
                    continue
                cands = []
                for cm in CODE.finditer(line):
                    if CODELINK.match(cm.group(2)):
                        continue
                    t = _clean(cm.group(2))
                    first = t.rstrip("/").split("/")[0]
                    if _pathlike(t) and (first in tops or exists(posixpath.join(base, first))):
                        t = t.rstrip("/")
                        alt = posixpath.normpath(posixpath.join(base, t))
                        cands.append((cm.group(2).strip(), t, alt))
                bare = CODE.sub(lambda mm: " " * len(mm.group(0)), line)
                raws = [lm.group(1) for lm in LINK.finditer(bare)]
                rd = REFDEF.match(bare)
                if rd:
                    raws.append(rd.group(1))
                raws += [hm.group(1) for hm in HTMLREF.finditer(bare)]
                for raw in raws:
                    if raw.startswith("#") or SCHEME.match(raw):
                        continue
                    t = _clean(unquote(raw))
                    if not t or not _pathlike(t, need_slash=False, dotdot=True):
                        continue
                    full = posixpath.normpath(posixpath.join(base, t.rstrip("/")))
                    if full == ".":
                        continue
                    if full == ".." or full.startswith("../"):
                        if not _match(raw, skip_targets):
                            findings.append(f"{doc}:{n} links to '{raw}' which points outside the repository; fix the link or add its glob to ignore_targets.")
                        continue
                    cands.append((raw, full, None))
                for shown, full, alt in cands:
                    if (shown, full) in seen:
                        continue
                    seen.add((shown, full))
                    if exists(full) or (alt is not None and exists(alt)):
                        continue
                    if _match(full, skip_targets) or _match(shown, skip_targets):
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
