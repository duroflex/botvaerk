# Botværk check engine

Deterministic, read-only checks for the stages of the flow. One check is one file with one rule; the runner, context, config and report are separate modules. Python stdlib only, no pins. Contract and rationale: see the stage-toolkit design (section 3). Version in `VERSION`.

## CLI

Run from `toolkit/` (or set `PYTHONPATH=toolkit`):

    python3 -m botvaerk_checks run --event pr --fixture f.json [--stage build] [--only build.pr-closes] [--format md|json]
    python3 -m botvaerk_checks list
    python3 -m botvaerk_checks explain build.pr-closes

Exit code 1 if any check FAILs (a WARN is shown in the table and never fails). The markdown table is also appended to `$GITHUB_STEP_SUMMARY` when set. `--project-checks DIR` (default `.botvaerk/checks`) adds project checks; their ids must start with `project.`. Contexts: `--context fixture|github|local`.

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

Create `botvaerk_checks/checks/<name>.py` (or `.botvaerk/checks/<name>.py` in a child repo) with a class that has `id`, `stage`, `owner`, `events`, `requires` and `run(ctx) -> Result`, and expose `CHECKS = [MyCheck()]`. A check never fetches data or prints. Return SKIP only when the facet does not apply, and give the reason as a finding. Add `tests/test_<name>.py` with PASS, FAIL and SKIP fixtures; `test_contract.py` runs every check against an empty fixture.

## Owner rule

Every check, built-in or project, has exactly one `owner`: the role that owns the rule and answers for it when it fails. It must be one of the roles in `botvaerk_checks/roles.py`: product-owner, ux, developer, sre, architect, compliance, qa, flow (each with a one-line domain description there). `test_contract.py` fails a check with a missing or unknown owner, so project checks in `.botvaerk/checks/` need an owner too. The report, `list` and `explain` show the owner.

## Params

- `build.base-allowed`: `{"allowed_bases": [{"head": "claude/*", "bases": ["batch/*"]}, {"head": "dependabot/*", "bases": ["main"], "author": "dependabot[bot]"}]}`. An ordered list of rules; each has a `head` glob, a list of `bases` globs and an optional `author` (the PR author's login, so a rule cannot be claimed by someone else). The first rule whose head matches (and whose author matches, if given) decides: the base must match one of its `bases`, else FAIL. No matching rule = FAIL. Hard-coded, not configurable: a `claude/*` head never targets a `claude/*` base (no stacked PRs), even if a rule allows it. Default without `allowed_bases`: every head may target only `main` (legacy param `default_branch`, default `main`, still honoured). Config is read from the trusted root only, so a PR cannot widen its own bases. A leading `origin/` on the base (local context, `--base origin/main`) is ignored.
- `build.base-allowed` `base_paths` (optional per rule): `{"head": "claude/*", "bases": ["batch/*", "main"], "base_paths": {"main": [".github/workflows/*", ".github/actions/*", ".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS", ".botvaerk/*", "toolkit/*"]}}` (list the same paths the merge bot refuses, or such PRs get stuck). Known limit: a rename out of a protected path is judged by its new name only, so it fails on `main` (safe side). When the PR base matches a key, the PR must change at least one file matching that key's globs, else FAIL ("target a batch/* branch", or the rule's optional `else_hint`). This lets `claude/*` PRs that change CI, config or toolkit go straight to `main` for the owner to review, while all other PRs must use a batch. `*` matches `/`. Read from the trusted root only.
- `build.protected-path-pure`: `{"protected_paths": [...]}` (default: `.github/workflows/*`, `.github/actions/*`, the CODEOWNERS files, `.botvaerk/*`, `toolkit/*`, the set the merge bot refuses). WARN (never blocks, exit code stays 0) when a PR changes a protected path and also other files, so the owner sees mixed PRs. The merge bot is unchanged and still refuses protected paths.
- `build.base-is-main`: alias of `build.base-allowed`; it follows the same params including `allowed_bases` (so it does not fail integration PRs when those are configured), kept for one minor version (remove after the next minor).
- `build.base-is-main` params: `{"default_branch": "main"}` is the branch a PR must target (default `main`); any other base, including a `claude/...` parent branch or a dependabot PR, fails.
- `any.context-lint` (weekly, local; facet `tree`): lints the `*.md` files of the repo. `{"deprecated_phrases": ["old term", {"phrase": "old name", "reason": "renamed to X", "ignore_paths": ["docs/history/*"]}], "ignore_paths": ["CHANGELOG.md"], "ignore_targets": ["gen/*"]}`. Rule 1: a case-insensitive substring match of a deprecated phrase is reported as `file:line` with its reason (no phrases configured = the rule passes). Rule 2: dead paths. Backticked tokens that look like repo paths (contain `/`, no spaces, none of `<>{}*$|()[]=,;`, not URLs) and relative markdown link targets are checked; a `#anchor` or `:line` suffix is dropped. Backticked tokens resolve from the repo root and count only if their first segment is a top-level entry of the tree (so prose like `a/b` is ignored); a backticked path is also alive if it exists relative to the doc's directory; link targets, reference definitions (`[r]: target`) and `href`/`src` attributes resolve relative to the file's directory, `../` is normalised, and a link that escapes the repo root is a finding (a root-absolute `/x` link is skipped). Inline code is not scanned for links. A path exists if it is a tracked file or a directory containing one. Fenced code blocks (any indentation; closing fence must use the same character, at least as long, no info string) and 4-space indented code blocks outside lists are skipped for rule 2. `ignore_paths`, `ignore_targets` and `deprecated_phrases` must be lists; a wrong shape or a null entry is reported as a finding instead of crashing. A line containing `lint:allow` (for example `<!-- lint:allow -->`) is exempt from both rules. `ignore_paths` (globs of `.md` files) applies to both rules, `ignore_targets` (globs, matched against the path as written and as resolved) to rule 2 only. PASS without findings; FAIL with one sentence per finding (at most 50, the last says "and N more"); SKIP when the tree is empty. Generated or gitignored files that docs mention are not tracked, so list them in `ignore_targets`.

## Waivers

Only the owner can waive, in two ways. A WAIVED result always shows the reason.

- `.botvaerk/config.json`: `{"owner": "login", "waivers": {"<id or glob>": "<reason, issue #>"}, "params": {"<id>": {}}}`. Unknown top-level keys are ignored, with a one-line `note:` on stderr.
  - `params["build.changelog-fragment"]`: `fragments_dir` (default `changelog.d`) and `enabled` (default `true`). A child repo without changelog fragments sets `{"enabled": false}`; the check then returns SKIP with the finding "changelog fragments are not used in this repo (params.enabled=false in .botvaerk/config.json)". It is read from the owner's trusted config, so a PR cannot flip it.
- Label `gate:waived` (all checks) or `gate:waived:<id>` set by the `owner` login (checked on the label event actor). Labels set by anyone else are ignored and noted in the evidence.

## Inventory

`data/inventory.jsonl` (JSON Lines) lists every always-do step per stage and which check covers it. Line 1 is the header `{"schema":"botvaerk-inventory/1"}`; every following line is one row object, no trailing commas, rows sorted by `id` (ASCII), so you insert a new row in its sorted position and parallel PRs edit different lines. Load it with `botvaerk_checks.inventory.load()`, which validates header, one object per line, sort order and unique ids. Keys: `id` (`<stage>.<name>`, unique), `stage`, `kind` (`D` deterministic, `J` judgement, `external`), `check` (check id, null for J and external), `stamp` (check that verifies a J artifact), `planned`, `step`. Every registered check must appear in at least one row. When your PR registers a check, add or flip its row to `planned: false`; `tests/test_inventory.py` fails with "mark planned=false" or "registered checks without an inventory row" until you do. Project-only steps live in the child repo, not here.

## Trust boundary

In CI a PR must not judge itself. `run --event pr` requires `--trusted-root DIR` (the base checkout) and exits 2 without it. With `--trusted-root`, project checks (`<trusted>/.botvaerk/checks`, overriding `--project-checks`), `config.json` and `profile.md` are read only from there and replace whatever the context supplies; a missing `config.json` means built-in defaults, no waivers, owner "". `--data-root DIR` (the head checkout) is handed to the context loader as data; no code under it is ever imported. A PR that changes rules is judged by the old rules; `build.rule-change-notice` lists such files in its evidence. The git-guard keys `allowed_types`, `branch_prefix`, `protected_branches` are accepted in `config.json` and ignored by the engine.

`--context local` without `--trusted-root` builds its own trusted root: `.botvaerk/` as of `git merge-base <--base, default origin/main> HEAD`, exported to a temp dir (empty = built-in defaults when the merge-base has none) and removed afterwards, so a waiver added in the working tree never applies. `GitHubContext.config`/`profile` are built-in defaults (never read from the PR head); `read(path)` stays head-based, data only. Any `gh` failure (`GhError`) exits 2 as `error: ...`.

Context shapes (github): `check_runs` are the raw GitHub check-run dicts (id, name, status, conclusion, started_at, completed_at, check_suite, details_url, app). `comments` are `{user, author_association, body, created_at, url, source}` with `source` `pr` or `issue`. `labels` is the union of PR and linked-issue label names. The linked issue is the branch number, else the first `Closes/Fixes/Resolves #N` in the PR body (branch wins).

    python3 -m botvaerk_checks run --event pr --trusted-root trusted --data-root head --context github
