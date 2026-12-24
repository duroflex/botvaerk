"""The Architecture Definition Document has every template section, and a PR that adds, deletes or renames a component changes it.

Opt in: `params: {"build.architecture-document": {"document": "docs/architecture/architecture-definition.md",
"component_paths": ["deploy/apps/*/Chart.yaml"]}}` in `.botvaerk/config.json` (read from the trusted root).
Without it the check SKIPs; `null` or another value that is no object FAILs.

Sections are the numbered `## ` headings of the architect skill's template, read from this toolkit checkout.
Numbering and case are ignored. A heading inside a code fence or HTML comment does not count, and a section
without any text of its own is missing. `component_paths` uses CODEOWNERS patterns; a plain edit of a matching
file passes. A pattern that matches no file in the repo is a WARN that names it. `planned_paths` takes the same patterns
for places that have no component yet: matched like `component_paths`, without that warning.
Component changes need the PR's file list from GitHub, which GitHub diffs against the merge base.
"""
import os
import re

from ..api import Result, Status
from ..lib import codeowners as co

TEMPLATE = os.path.join(os.path.dirname(__file__), "..", "..", "..",
                        "plugins", "botvaerk", "skills", "architect", "references", "architecture-definition-template.md")
# Shorter names also accepted for a template heading (both lower case). Exact matches only.
ALIASES = {
    "scope and vision": ("vision",),
    "building blocks and gap analysis": ("building blocks and gaps",),
}
NUMBERED = re.compile(r"^##[ \t]+\d+\.[ \t]+(.+?)[ \t]*$", re.MULTILINE)
HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?[ \t]*$")
FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})(.*)$")
COMMENT = re.compile(r"<!--.*?(?:-->|$)")


def required_sections():
    """The numbered level-2 headings of the template, in order; [] when the template cannot be read."""
    try:
        with open(TEMPLATE, encoding="utf-8") as f:
            return NUMBERED.findall(f.read())
    except (OSError, UnicodeDecodeError):
        return []


def _key(title):
    title = re.sub(r"[ \t]+#+$", "", title)
    return " ".join(re.sub(r"^\d+(?:\.\d+)*[.)]?[ \t]+", "", title).split()).casefold()


def filled_sections(text):
    """Names of the level-2 sections that have text. Subheadings and fence markers are not text."""
    filled, section, fence, comment = set(), None, "", False
    for line in text.splitlines():
        if not fence:
            if comment:
                if "-->" not in line:
                    continue
                line, comment = line.split("-->", 1)[1], False
            line = COMMENT.sub(lambda m: "" if m.group().endswith("-->") else "<!--", line)
            if "<!--" in line:
                line, comment = line.split("<!--", 1)[0], True
        mark = FENCE.match(line)
        if fence:
            if mark and mark.group(1).startswith(fence) and not mark.group(2).strip():
                fence = ""
                continue
        elif mark:
            fence = mark.group(1)
            continue
        else:
            heading = HEADING.match(line)
            if heading:
                if len(heading.group(1)) <= 2:
                    section = _key(heading.group(2) or "") if len(heading.group(1)) == 2 else None
                continue
        if section and line.strip():
            filled.add(section)
    return filled


def _inside_repo(path):
    """True for a non-empty relative path without `.` or `..` segments."""
    return isinstance(path, str) and bool(path.strip()) and not path.startswith(("/", "~")) and "\\" not in path \
        and not any(part in (".", "..") for part in path.split("/"))


def _config_errors(params):
    errors = []
    unknown = sorted(set(params) - {"document", "component_paths", "planned_paths"})
    if unknown:
        errors.append(f"unknown key(s) {', '.join(unknown)}; use only document, component_paths and planned_paths")
    if not _inside_repo(params.get("document")):
        errors.append("document must be a relative path inside the repo, without '.' or '..'")
    for key in ("component_paths", "planned_paths"):
        patterns = params.get(key, [])
        if not isinstance(patterns, list) or not all(isinstance(p, str) and _inside_repo(p.lstrip("/")) for p in patterns):
            errors.append(f"{key} must be a list of path patterns inside the repo, without '.' or '..'")
    return errors


def _component_changes(changes, patterns):
    """One line for each component file the PR adds, deletes or renames."""
    out = []
    for f in changes:
        status, new, old = f.get("status"), f["filename"], f.get("previous_filename")
        if status not in ("added", "copied", "removed", "renamed"):
            continue
        names = [new, old] if status == "renamed" and old else [new]
        if any(co.matches(p, n) for p in patterns for n in names):
            out.append(f"{status} {old} -> {new}" if len(names) > 1 else f"{status} {new}")
    return sorted(out)


class ArchitectureDocument:
    id = "build.architecture-document"
    stage = "build"
    owner = "architect"
    events = frozenset({"pr", "local"})
    requires = frozenset({"pr", "changed_files", "tree"})

    def _fail(self, findings, evidence=""):
        return Result(self.id, Status.FAIL, tuple(findings), evidence)

    def run(self, ctx):
        try:
            params = ctx.config.params(self.id)
        except (TypeError, ValueError):  # null, a number, a string: dict() cannot take it
            return self._fail([f'params.{self.id} must be a JSON object such as {{"document": "docs/architecture.md"}}; '
                               "remove the key to turn the check off"])
        if not params:
            return Result(self.id, Status.SKIP, (f"no architecture document configured (params.{self.id} in .botvaerk/config.json)",))
        errors = _config_errors(params)
        if errors:
            return self._fail(f"params.{self.id}: {e}" for e in errors)
        path, current = params["document"], params.get("component_paths", [])
        patterns = [*current, *params.get("planned_paths", [])]
        required = required_sections()
        if not required:
            return self._fail([f"cannot read the section list from the template {os.path.normpath(TEMPLATE)}; use a full botvaerk checkout"])
        findings = []
        root = getattr(ctx, "cwd", None)  # local context: a symlink must not lead out of the checkout
        escapes = root is not None and not os.path.realpath(os.path.join(root, path)).startswith(os.path.realpath(root) + os.sep)
        text = None if escapes else ctx.read(path)
        if text is None:
            findings.append(f"cannot read {path} inside the repo; add the document or fix params.{self.id}.document")
        else:
            filled = filled_sections(text)
            missing = [s for s in required if not filled & {_key(s), *ALIASES.get(_key(s), ())}]
            if missing:
                findings.append(f"{path} lacks these sections or they are empty: {'; '.join(missing)}. "
                                "Add each as a '## ' heading with text under it")

        changes = ctx.pr_file_changes if ctx.pr else []
        if not patterns:
            scope = "component changes not checked: no component_paths configured"
        elif not changes:
            scope = "component changes not checked: no pull request file list here"
        else:
            scope = "component changes checked"
            hits = _component_changes(changes, patterns)
            if hits and not any(f["filename"] == path and f.get("status") != "removed" for f in changes):
                findings.append(f"the PR changes which components exist ({', '.join(hits)}) but not {path}; "
                                "update the document in this PR")
        warnings = []
        if current:
            tree = ctx.tree
            if not tree:
                scope += ", patterns not checked for matches: no repo file list here"
            else:  # the PR's old names count: a PR may remove the last file of a pattern
                known = [*tree, *(n for f in changes for n in (f["filename"], f.get("previous_filename")) if n)]
                unmatched = [p for p in current if not any(co.matches(p, n) for n in known)]
                if unmatched:
                    warnings.append(f"params.{self.id}.component_paths: no file in the repo matches "
                                    f"{', '.join(repr(p) for p in unmatched)}; fix or remove the pattern")
        if findings:
            return self._fail(findings + warnings, f"{path}, {scope}")
        return Result(self.id, Status.WARN if warnings else Status.PASS, tuple(warnings),
                      f"{path}: {len(required)} sections, {scope}")


CHECKS = [ArchitectureDocument()]
