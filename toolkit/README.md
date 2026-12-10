# Botværk check engine

Deterministic, read-only checks for the stages of the flow. One check is one file with one rule; the runner, context, config and report are separate modules. Python stdlib only, no pins. Contract and rationale: see the stage-toolkit design (section 3). Version in `VERSION`.

## CLI

Run from `toolkit/` (or set `PYTHONPATH=toolkit`):

    python3 -m botvaerk_checks run --event pr --fixture f.json [--stage build] [--only build.pr-closes] [--format md|json]
    python3 -m botvaerk_checks list
    python3 -m botvaerk_checks explain build.pr-closes

Exit code 1 if any check FAILs. The markdown table is also appended to `$GITHUB_STEP_SUMMARY` when set. `--project-checks DIR` (default `.botvaerk/checks`) adds project checks; their ids must start with `project.`. Only `--fixture` is implemented in this version.

## Calling it

A child repo runs the engine on every PR with the reusable workflow. Pin both the workflow and `toolkit_ref` to the same commit SHA:

    name: toolkit pr
    on:
      pull_request:
        types: [opened, edited, reopened, synchronize]
    permissions: {}
    jobs:
      checks:
        permissions:
          contents: read
          pull-requests: read
          issues: read
        uses: duroflex/botvaerk/.github/workflows/toolkit-pr.yml@<commit sha>
        with:
          toolkit_ref: <commit sha>

## Add a check

Create `botvaerk_checks/checks/<name>.py` (or `.botvaerk/checks/<name>.py` in a child repo) with a class that has `id`, `stage`, `events`, `requires` and `run(ctx) -> Result`, and expose `CHECKS = [MyCheck()]`. A check never fetches data or prints. Return SKIP only when the facet does not apply, and give the reason as a finding. Add `tests/test_<name>.py` with PASS, FAIL and SKIP fixtures; `test_contract.py` runs every check against an empty fixture.

## Waivers

Only the owner can waive, in two ways. A WAIVED result always shows the reason.

- `.botvaerk/config.json`: `{"owner": "login", "waivers": {"<id or glob>": "<reason, issue #>"}, "params": {"<id>": {}}}`. Unknown top-level keys are an error.
- Label `gate:waived` (all checks) or `gate:waived:<id>` set by the `owner` login (checked on the label event actor). Labels set by anyone else are ignored and noted in the evidence.

## Inventory

`data/inventory.json` lists every always-do step per stage and which check covers it: `{"schema":"botvaerk-inventory/1","steps":[...]}` with exactly one JSON object per line, so parallel PRs edit different lines. Keys: `id` (`<stage>.<name>`, unique), `stage`, `kind` (`D` deterministic, `J` judgement, `external`), `check` (check id, null for J and external), `stamp` (check that verifies a J artifact), `planned`, `step`. When your PR registers a check, flip `planned` to `false` on its line; `tests/test_inventory.py` fails with "mark planned=false" until you do. Project-only steps live in the child repo, not here.
