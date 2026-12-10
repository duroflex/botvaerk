# Botværk check engine

Deterministic, read-only checks for the stages of the flow. One check is one file with one rule; the runner, context, config and report are separate modules. Python stdlib only, no pins. Contract and rationale: see the stage-toolkit design (section 3). Version in `VERSION`.

## CLI

Run from `toolkit/` (or set `PYTHONPATH=toolkit`):

    python3 -m botvaerk_checks run --event pr --fixture f.json [--stage build] [--only build.pr-closes] [--format md|json]
    python3 -m botvaerk_checks list
    python3 -m botvaerk_checks explain build.pr-closes

Exit code 1 if any check FAILs. The markdown table is also appended to `$GITHUB_STEP_SUMMARY` when set. `--project-checks DIR` (default `.botvaerk/checks`) adds project checks; their ids must start with `project.`. Contexts: `--context fixture|github|local`.

## Add a check

Create `botvaerk_checks/checks/<name>.py` (or `.botvaerk/checks/<name>.py` in a child repo) with a class that has `id`, `stage`, `events`, `requires` and `run(ctx) -> Result`, and expose `CHECKS = [MyCheck()]`. A check never fetches data or prints. Return SKIP only when the facet does not apply, and give the reason as a finding. Add `tests/test_<name>.py` with PASS, FAIL and SKIP fixtures; `test_contract.py` runs every check against an empty fixture.

## Params

- `build.base-is-main`: `{"default_branch": "main"}` is the branch a PR must target (default `main`); any other base, including a `claude/...` parent branch or a dependabot PR, fails.

## Waivers

Only the owner can waive, in two ways. A WAIVED result always shows the reason.

- `.botvaerk/config.json`: `{"owner": "login", "waivers": {"<id or glob>": "<reason, issue #>"}, "params": {"<id>": {}}}`. Unknown top-level keys are an error; `protected_branches`, `branch_prefix` and `allowed_types` (the git-guard plugin's keys) are accepted and stored, with no behaviour here.
- Label `gate:waived` (all checks) or `gate:waived:<id>` set by the `owner` login (checked on the label event actor). Labels set by anyone else are ignored and noted in the evidence.

## Doctor and the manifest

`doctor` checks a project against its own declaration. No list of project parts lives in the toolkit, so projects of any shape can use it.

    python3 -m botvaerk_checks doctor [--root DIR | --trusted-root DIR --data-root DIR] [--event pr|local|dispatch] [--manifest PATH] [--repo OWNER/NAME] [--format md|json]

Exit 0 = all pass (SKIPs are listed with their reason), 1 = a FAIL, 2 = usage, config or manifest error. `--repo` lets doctor read the default branch's required status checks (read-only `gh api`); without it, or without access, that part reports SKIP with the reason. `--skip-status-checks` skips parts that need the token (SKIP, with the reason); `--only-status-checks` runs only those and executes no project code. The reusable workflow `.github/workflows/toolkit-doctor.yml` uses both: project code runs in the first step with no token, the token goes only to the second. The toolkit version is always the commit the workflow is called at (`job.workflow_sha`); there is no input to override it, and `workflow-pin` fails a caller that passes `toolkit_ref`.

**Trust boundary.** On a pull request the head is data, never rules or code. `--trusted-root` (the base commit) supplies the manifest, `config.json` (owner, waivers) and every project check module that is executed; `--data-root` (the PR head) is only read, for the existence and content of declared files, skills, workflow pins, test jobs and profile sections. Nothing from the data root is imported or executed; a check module that exists only in the head is reported SKIP ("added by this PR, judged after the owner merges"). `--root DIR` is shorthand for both and is for local use. `--event pr` refuses to start (exit 2) without `--trusted-root` and `--data-root`, with no fallback to the current directory. With `--event pr` and no manifest at base, doctor exits 0 with a SKIP row (bootstrapping); a missing `config.json` means built-in defaults, no owner, no waivers. The `rule-change-notice` row (always PASS) lists any of `manifest.json`, `config.json`, `profile.md` and `checks/*` that differ between the two roots, so the owner sees rule changes before merging. See design section 3a.

Project check modules run in a separate interpreter (empty directory, minimal environment without `GH_TOKEN`, 30 s limit). A module that calls `exit()`, `sys.exit()` or `os._exit()` while loading or running, hangs, or prints no valid result is a FAIL. `run` also turns `SystemExit` and `os._exit()` in check code into a FAIL or an import error (exit 2). Files and folders under `.botvaerk/` (config, profile, manifest, `checks/`) that resolve outside the project root, symlinks included, are refused. Duplicate JSON keys in the manifest or config are errors.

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
| `workflow-pin` | path, uses | the workflow has `uses: <uses>@<40-hex sha>` (block or flow style) and no `toolkit_ref`; all workflow-pin parts pin the same SHA |
| `test-job` | workflow, job, level | the workflow defines that job id |
| `required-status-check` | name | the default branch requires that status check |
| `codeowners` | path, pattern, owner | the CODEOWNERS file at `path` has a non-comment line starting with `pattern` that lists `owner` (exact token, e.g. `@duroflex`); one part per protected pattern. Use it for `/.github/workflows/` and `/.botvaerk/`: workflow files come from the PR head (design 3a), so the owner must be code owner. GitHub enforces this only when code-owner review is required, which doctor cannot make true; turn that on in branch protection |

`not_used` maps `"<kind>:<name>"` to a reason for a default part the project deliberately omits. Doctor accepts it and lists it in the report. Keys need a known part kind (or `inventory`) and must not also be declared in `parts`. A step in `data/inventory.json` needs a registered check, or an owner waiver in `config.json`, only for stages the manifest marks as used (and stage `any`). If `inventory.json` is missing from the toolkit, doctor FAILs ("inventory.json missing from the toolkit"), unless `not_used` has `"inventory:coverage"` with a non-empty reason; then it reports SKIP and shows that reason. Report ids are unique (a repeated part gets `#2`, ...).

### Add a part kind

Add `botvaerk_checks/parts/<kind>.py` with `KIND = "my-kind"`, `FIELDS = ("field", ...)` (required text fields) and `validate(part, root) -> list[str]` (one plain sentence per finding, saying how to fix; empty = pass). Optional: `validate_group(parts, root)` for rules across all parts of the kind, raise `parts.Skip("reason")` when the facet cannot be read, and set `NEEDS_TOKEN = True` if the validator reads a remote API (it then runs only in the token step, never beside project code). `root` offers `read`, `exists`, `profile`, `config`, `project_check_dir`, `required_status_checks()`. The registry finds the file; no existing code changes. Add a test with a PASS and a FAIL case.

### Versioning

The manifest schema is additive within a major version: old manifests keep passing on newer toolkits of the same major. A new part kind = a new file and a minor bump of `VERSION`. A manifest with a newer major (`botvaerk-manifest/2`) is refused with "needs a newer toolkit", never passed silently. A major bump ships `doctor --migrate`; today only v1 exists, so `--migrate` exits 2 saying there is nothing to migrate.

## Trust boundary of `run`

In CI a PR must not judge itself. `run --event pr` requires `--trusted-root DIR` (the base checkout) and exits 2 without it. With `--trusted-root`, project checks (`<trusted>/.botvaerk/checks`, overriding `--project-checks`), `config.json` and `profile.md` are read only from there and replace whatever the context supplies; a missing `config.json` means built-in defaults, no waivers, owner "". `--data-root DIR` (the head checkout) is handed to the context loader as data; no code under it is ever imported. A PR that changes rules is judged by the old rules; `build.rule-change-notice` lists such files in its evidence. The git-guard keys `allowed_types`, `branch_prefix`, `protected_branches` are accepted in `config.json` and ignored by the engine.

`--context local` without `--trusted-root` builds its own trusted root: `.botvaerk/` as of `git merge-base <--base, default origin/main> HEAD`, exported to a temp dir (empty = built-in defaults when the merge-base has none) and removed afterwards, so a waiver added in the working tree never applies. `GitHubContext.config`/`profile` are built-in defaults (never read from the PR head); `read(path)` stays head-based, data only. Any `gh` failure (`GhError`) exits 2 as `error: ...`.

Context shapes (github): `check_runs` are the raw GitHub check-run dicts (id, name, status, conclusion, started_at, completed_at, check_suite, details_url, app). `comments` are `{user, author_association, body, created_at, url, source}` with `source` `pr` or `issue`. `labels` is the union of PR and linked-issue label names. The linked issue is the branch number, else the first `Closes/Fixes/Resolves #N` in the PR body (branch wins).

    python3 -m botvaerk_checks run --event pr --trusted-root trusted --data-root head --context github

## Releasing the toolkit

Bump `toolkit/VERSION` (`MAJOR.MINOR.PATCH`) in your PR. When it merges to `main`, `.github/workflows/toolkit-tag.yml` creates the tag `toolkit-vX.Y.Z` at the merge commit. It never moves an existing tag and fails if the tag exists at another commit. Child projects pin the tag's full commit SHA (`uses: duroflex/botvaerk/.github/workflows/toolkit-doctor.yml@<sha>`), not the tag name.
