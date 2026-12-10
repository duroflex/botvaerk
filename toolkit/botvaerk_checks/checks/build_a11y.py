"""UI changes come with an accessibility report that has no serious or critical violations.

Params: report_path (default "a11y-report.json"), ui_globs (default common UI file types).
Report format: {"violations": [{"impact": "serious", ...}]}.
"""
import fnmatch
import json

from ..api import Result, Status

UI = ["*.html", "*.css", "*.tsx", "*.jsx", "*.vue", "*.swift", "*.kt"]
BAD = {"serious", "critical"}


class A11y:
    id = "build.a11y"
    stage = "build"
    owner = "ux"
    events = frozenset({"pr", "local"})
    requires = frozenset({"changed_files"})

    def run(self, ctx):
        p = ctx.config.params(self.id)
        path = p.get("report_path") or "a11y-report.json"
        globs = p.get("ui_globs") or UI
        ui = [f for f in ctx.changed_files if any(fnmatch.fnmatchcase(f, g) for g in globs)]
        if not ui:
            return Result(self.id, Status.SKIP, ("no UI files changed",))
        text = ctx.read(path)
        if text is None:
            return Result(self.id, Status.FAIL, (f"UI files changed but {path} is missing; run the accessibility scan and commit the report",), f"{len(ui)} UI files")
        try:
            violations = json.loads(text)["violations"]
            bad = [v for v in violations if str(v.get("impact")).strip().lower() in BAD]
        except (ValueError, KeyError, TypeError, AttributeError):
            return Result(self.id, Status.FAIL, (f"{path} is not valid JSON of the form {{\"violations\": [...]}}",), path)
        if bad:
            return Result(self.id, Status.FAIL, (f"{len(bad)} serious or critical accessibility violations in {path}; fix them",), path)
        return Result(self.id, Status.PASS, evidence=f"{path}, {len(violations)} violations, none serious")


CHECKS = [A11y()]
