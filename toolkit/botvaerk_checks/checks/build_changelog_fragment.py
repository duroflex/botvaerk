"""Changelog rules: well-formed fragments, no CHANGELOG.md edit, and a fragment for the branch issue.

Params (build.changelog-fragment): enabled (default true; false returns SKIP for repos without
fragments), fragments_dir (default changelog.d). Changed fragments must be named
<issue>-<topic>.md or legacy-<n>-<topic>.md and be non-empty. CHANGELOG.md is edited only on a release
branch or with label changelog-edit. A branch naming issue N adds <dir>/N-*.md, unless type docs or
label no-changelog. Dependabot and release branches need no fragment.
"""
import re

from ..api import Result, Status

NAME = re.compile(r"^(?:\d+|legacy-\d+)-[a-z0-9]+(?:-[a-z0-9]+)*\.md$")
BRANCH = re.compile(r"^claude/([a-z]+)-(?:(\d+)-)?(.*)$")
RELEASE = re.compile(r"^claude/[a-z]+-(?:\d+-)?release(?:-|$)")


class ChangelogFragment:
    id = "build.changelog-fragment"
    stage = "build"
    owner = "developer"
    events = frozenset({"pr", "local"})
    requires = frozenset({"pr", "files", "labels"})

    def run(self, ctx):
        params = ctx.config.params(self.id)
        if params.get("enabled", True) is False:
            return Result(self.id, Status.SKIP, (
                "changelog fragments are not used in this repo (params.enabled=false in .botvaerk/config.json)",))
        if not ctx.pr:
            return Result(self.id, Status.SKIP, ("no pull request in context",))
        ref = ctx.pr.get("head_ref", "")
        ev = f"branch {ref}, {len(ctx.changed_files)} changed files"
        if ref.startswith("dependabot/"):
            return Result(self.id, Status.PASS, evidence=ev)
        d = params.get("fragments_dir", "changelog.d").rstrip("/")
        changed, labels = list(ctx.changed_files), set(ctx.labels)
        errs = []
        for f in sorted(changed):
            head, _, name = f.rpartition("/")
            if head != d or name == "README.md" or name == ".gitkeep":
                continue
            if not name.endswith(".md"):
                errs.append(f"{f}: fragments are .md files")
                continue
            if not NAME.match(name):
                errs.append(f"{f}: name must be <issue>-<topic>.md or legacy-<n>-<topic>.md")
            text = ctx.read(f)
            if text is not None and not text.strip():
                errs.append(f"{f}: fragment is empty")
        release = bool(RELEASE.match(ref))
        if "CHANGELOG.md" in changed and not release and "changelog-edit" not in labels:
            errs.append(f"CHANGELOG.md is edited only on a release branch; add a fragment in {d}/ instead")
        m = BRANCH.match(ref)
        if m and not release:
            typ, issue = m.group(1), m.group(2)
            if issue and typ != "docs" and "no-changelog" not in labels:
                prefix = f"{d}/{issue}-"
                if not any(c.startswith(prefix) and c.endswith(".md") for c in changed):
                    errs.append(f"branch names issue #{issue} but the PR adds no fragment {d}/{issue}-<topic>.md")
        return Result(self.id, Status.FAIL if errs else Status.PASS, tuple(errs), ev)


CHECKS = [ChangelogFragment()]
