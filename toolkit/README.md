# Botværk check engine

Deterministic, read-only checks for the stages of the flow. One check is one file with one rule; the runner, context, config and report are separate modules. Python stdlib only, no pins. Contract and rationale: see the stage-toolkit design (section 3). Version in `VERSION`.

## CLI

Run from `toolkit/` (or set `PYTHONPATH=toolkit`):

    python3 -m botvaerk_checks run --event pr --fixture f.json [--stage build] [--only build.pr-closes] [--format md|json]
    python3 -m botvaerk_checks list
    python3 -m botvaerk_checks explain build.pr-closes

Exit code 1 if any check FAILs. The markdown table is also appended to `$GITHUB_STEP_SUMMARY` when set. `--project-checks DIR` (default `.botvaerk/checks`) adds project checks; their ids must start with `project.`. Only `--fixture` is implemented in this version.

## Add a check

Create `botvaerk_checks/checks/<name>.py` (or `.botvaerk/checks/<name>.py` in a child repo) with a class that has `id`, `stage`, `events`, `requires` and `run(ctx) -> Result`, and expose `CHECKS = [MyCheck()]`. A check never fetches data or prints. Return SKIP only when the facet does not apply, and give the reason as a finding. Add `tests/test_<name>.py` with PASS, FAIL and SKIP fixtures; `test_contract.py` runs every check against an empty fixture.

## Waivers

Only the owner can waive, in two ways. A WAIVED result always shows the reason.

- `.botvaerk/config.json`: `{"owner": "login", "waivers": {"<id or glob>": "<reason, issue #>"}, "params": {"<id>": {}}}`. Unknown top-level keys are an error; `protected_branches`, `branch_prefix` and `allowed_types` (the git-guard plugin's keys) are accepted and stored, with no behaviour here.
- Label `gate:waived` (all checks) or `gate:waived:<id>` set by the `owner` login (checked on the label event actor). Labels set by anyone else are ignored and noted in the evidence.

## Doctor and the manifest

`doctor` checks a project against its own declaration. No list of project parts lives in the toolkit, so projects of any shape can use it.

    python3 -m botvaerk_checks doctor [--root DIR] [--manifest PATH] [--repo OWNER/NAME] [--format md|json]

Exit 0 = all pass (SKIPs are listed with their reason), 1 = a FAIL, 2 = usage, config or manifest error. `--repo` lets doctor read the default branch's required status checks (read-only `gh api`); without it, or without access, that part reports SKIP with the reason. In CI, call the reusable workflow `.github/workflows/toolkit-doctor.yml`.

### Declare parts: `.botvaerk/manifest.json`

```json
{
  "schema": "botvaerk-manifest/1",
  "owner": "login",
  "stages": {"new": {"used": true}, "operate": {"used": false, "reason": "no production yet"}},
  "parts": [
    {"kind": "profile-section", "title": "Required Spec headings"},
    {"kind": "skill", "name": "devsecops", "path": ".claude/skills/devsecops/SKILL.md"},
    {"kind": "check-module", "path": ".botvaerk/checks/risk.py"},
    {"kind": "workflow-pin", "path": ".github/workflows/botvaerk-pr.yml", "uses": "duroflex/botvaerk/.github/workflows/toolkit-pr.yml"},
    {"kind": "test-job", "workflow": ".github/workflows/ci.yml", "job": "unit", "level": "unit"},
    {"kind": "required-status-check", "name": "botvaerk-pr"}
  ],
  "not_used": {"skill:deploy": "no deployments yet"}
}
```

All six stages (`new ready build validate deliver operate`) must be declared; `used: false` needs a `reason`. Unknown keys fail. The schema is `schema/manifest.v1.json`.

| kind | fields | passes when |
|---|---|---|
| `file` | path | the file or folder exists |
| `profile-section` | title | the heading exists in `.botvaerk/profile.md` and has text |
| `skill` | name, path | `path` is a SKILL.md whose front matter `name` equals `name` |
| `check-module` | path | a module in `.botvaerk/checks/` loads, every id starts with `project.`, each check returns a Result on an empty context |
| `workflow-pin` | path, uses | the workflow has `uses: <uses>@<40-hex sha>`; all workflow-pin parts pin the same SHA |
| `test-job` | workflow, job, level | the workflow defines that job id |
| `required-status-check` | name | the default branch requires that status check |

`not_used` maps `"<kind>:<name>"` to a reason for a default part the project deliberately omits. Doctor accepts it and lists it in the report. A step in `data/inventory.json` (when that file exists) needs a registered check, or an owner waiver in `config.json`, only for stages the manifest marks as used (and stage `any`).

### Add a part kind

Add `botvaerk_checks/parts/<kind>.py` with `KIND = "my-kind"`, `FIELDS = ("field", ...)` (required text fields) and `validate(part, root) -> list[str]` (one plain sentence per finding, saying how to fix; empty = pass). Optional: `validate_group(parts, root)` for rules across all parts of the kind, and raise `parts.Skip("reason")` when the facet cannot be read. `root` offers `read`, `exists`, `profile`, `config`, `project_check_dir`, `required_status_checks()`. The registry finds the file; no existing code changes. Add a test with a PASS and a FAIL case.

### Versioning

The manifest schema is additive within a major version: old manifests keep passing on newer toolkits of the same major. A new part kind = a new file and a minor bump of `VERSION`. A manifest with a newer major (`botvaerk-manifest/2`) is refused with "needs a newer toolkit", never passed silently. A major bump ships `doctor --migrate`; today only v1 exists, so `--migrate` exits 2 saying there is nothing to migrate.
