"""A release note exists, is not empty, and has a Rollback line.

The note is the file at params release_note_path (default RELEASE_NOTES.md), else a '### Release note'
section in a comment or the PR body.
"""
import re

from ..api import Result, Status

SECTION = re.compile(r"^(#{1,6})\s*Release note\b.*$", re.I | re.M)
ROLLBACK = re.compile(r"^\W*Rollback\b[^:\n]*:?\s*(.*)$", re.I | re.M)


def section(text):
    m = SECTION.search(text or "")
    if not m:
        return None
    rest = text[m.end():]
    nxt = re.search(r"^#{1,%d}\s" % len(m.group(1)), rest, re.M)
    return (rest[:nxt.start()] if nxt else rest).strip()


class ReleaseNote:
    id = "deliver.release-note"
    stage = "deliver"
    events = frozenset({"pr", "release", "local"})
    requires = frozenset()

    def run(self, ctx):
        path = ctx.config.params(self.id).get("release_note_path", "RELEASE_NOTES.md")
        text, where = ctx.read(path), path
        if text is None:
            sources = [(c.get("body"), c.get("url") or "comment") for c in reversed(ctx.comments)]
            if ctx.pr:
                sources.append((ctx.pr.get("body"), "PR body"))
            for body, w in sources:
                text = section(body)
                if text is not None:
                    where = w
                    break
        if text is None:
            return Result(self.id, Status.SKIP, (f"no release note yet: no file {path} and no '### Release note' section",))
        if not text.strip():
            return Result(self.id, Status.FAIL, ("the release note is empty; say what changed and for whom",), where)
        m = ROLLBACK.search(text)
        if not m or not (m.group(1).strip() or text[m.end():].strip()):
            return Result(self.id, Status.FAIL, ("add a 'Rollback step:' line with one step to undo this release",), where)
        return Result(self.id, Status.PASS, evidence=where)


CHECKS = [ReleaseNote()]
