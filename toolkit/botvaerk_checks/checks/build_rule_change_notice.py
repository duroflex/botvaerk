"""Notes which trusted rule files this change touches; always PASS.

Rules come from the base commit, so a change to them is judged by the old rules. The note in the
evidence lets the owner see the change before merging. Rule files: .botvaerk/config.json,
.botvaerk/manifest.json, .botvaerk/profile.md, .botvaerk/rules.json, .botvaerk/checks/** and toolkit/**.
"""
from ..api import Result, Status

RULE_FILES = {".botvaerk/config.json", ".botvaerk/manifest.json", ".botvaerk/profile.md", ".botvaerk/rules.json"}
RULE_DIRS = (".botvaerk/checks/", "toolkit/")


def _path(entry):
    if isinstance(entry, dict):
        return entry.get("path") or entry.get("filename") or ""
    return str(entry)


def is_rule_file(path):
    return path in RULE_FILES or path.startswith(RULE_DIRS)


class RuleChangeNotice:
    id = "build.rule-change-notice"
    stage = "build"
    owner = "architect"
    events = frozenset({"pr", "local"})
    requires = frozenset({"files"})

    def run(self, ctx):
        hit = sorted({p for p in map(_path, ctx.changed_files) if is_rule_file(p)})
        if not hit:
            return Result(self.id, Status.PASS, evidence="no rule files changed")
        return Result(self.id, Status.PASS,
                      evidence=f"rule files changed (judged by the old rules until merged): {', '.join(hit)}")


CHECKS = [RuleChangeNotice()]
