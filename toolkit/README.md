# Botværk check engine

Deterministic, read-only checks for the stages of the flow. One check is one file with one rule; the runner, context, config and report are separate modules. Python stdlib only, no pins. Contract and rationale: see the stage-toolkit design (section 3). Version in `VERSION`.

## CLI

Run from `toolkit/` (or set `PYTHONPATH=toolkit`):

    python3 -m botvaerk_checks run --event pr --fixture f.json [--stage build] [--only build.pr-closes] [--format md|json]
    python3 -m botvaerk_checks list
    python3 -m botvaerk_checks explain build.pr-closes
    python3 -m botvaerk_checks areas list|of|fit|claim   # see Areas

To move a project from 0.14.0 to 1.0, use `python3 -m botvaerk_migrate` (see `docs/migrate.md`).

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
        uses: duroflex/botvaerk/.github/workflows/reusable-toolkit-pr.yml@<commit sha>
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
        uses: duroflex/botvaerk/.github/workflows/reusable-toolkit-pr.yml@<commit sha>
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
        uses: duroflex/botvaerk/.github/workflows/reusable-toolkit-pr.yml@<commit sha>
        with:
          toolkit_ref: <commit sha>

Botværk runs its own checks with the same workflow (`.github/workflows/pr-own-checks.yml`). Only there may `toolkit_ref` be left out: the engine is then the one of the base commit. To start it by hand or from a bot, give the calling workflow a `workflow_dispatch` input `pr` and start it on the pull request's head branch. `scripts/check_own_checks.py` fails when a check neither runs in Botværk's workflows nor is listed under `does_not_fit`.

## Calling the QA queue

`.github/workflows/merge-qa-queue.yml` (labels PRs `qa:needed`/`qa:done`) is reusable too. Call it from a workflow triggered by `pull_request` and `issue_comment`, pinned to a commit SHA, with `toolkit_ref` set to the same SHA (empty keeps the base commit's own `toolkit/`, for this repo):

    uses: duroflex/botvaerk/.github/workflows/merge-qa-queue.yml@<commit sha>
    with:
      toolkit_ref: <commit sha>

The calling job must grant `contents: read`, `pull-requests: write` and `issues: write`. Optional `runs_on` sets the runner label (default `ubuntu-latest`), e.g. a self-hosted runner scale set.

## Add a check

Create `botvaerk_checks/checks/<name>.py` (or `.botvaerk/checks/<name>.py` in a child repo) with a class that has `id`, `stage`, `owner`, `events`, `requires` and `run(ctx) -> Result`, and expose `CHECKS = [MyCheck()]`. A check never fetches data or prints. Return SKIP only when the facet does not apply, and give the reason as a finding. Add `tests/test_<name>.py` with PASS, FAIL and SKIP fixtures; `test_contract.py` runs every check against an empty fixture.

## Owner rule

Every check, built-in or project, has exactly one `owner`: the role that owns the rule and answers for it when it fails. It must be one of the roles in `botvaerk_checks/roles.py`: product-owner, ux, developer, sre, architect, compliance, qa, flow (each with a one-line domain description there). `test_contract.py` fails a check with a missing or unknown owner, so project checks in `.botvaerk/checks/` need an owner too. The report, `list` and `explain` show the owner.

## Areas

A CODEOWNERS area is the unit one agent owns at a time, so that agents can work in parallel. A comment header names the area of the rules below it, until the next header. A rule outside a header is its own area, named by its pattern. An area marked `(shared)` may be changed together with any one other area and cannot be claimed. All of this is in comments, so the forge reads a plain CODEOWNERS file.

    # area: api
    /api/ @team
    # area: docs (shared)
    /docs/ @team

The commands run inside the repository and read CODEOWNERS from the working tree, so you can try a draft before you commit it.

- `areas list`: each area, whether it is shared, its patterns and its number of tracked files.
- `areas of PATH...`: the area of each path (or `unowned`), and `shared` when it is.
- `areas fit [--last 150] [--ref origin/main] [--min PCT] [--format md|json]`: judges the last first-parent changes of the ref against the areas. A change fits when it stays in one area (shared files aside) or touches shared areas only. A change with no owned file is left out. Also lists the area combinations and files that cross most often. With `--min`, exit 1 when the fit percent is lower or no change was counted.
- `areas claim [AREA]`, `areas claim --clear`: shows, sets or clears the area of this worktree. The claim is one line in the file `botvaerk-area` in the worktree's git dir, so it is never committed.

`build.pr-area` keeps a PR in one area. `build.area-claim` checks the claim locally, also before a push through the `botvaerk-guard` plugin, whose hook refuses a Write or Edit of a file in another area (it needs `toolkit_path` or `BOTVAERK_TOOLKIT` to find the toolkit).

## Protected paths (one source)

The top-level `protected_paths` of `.botvaerk/config.json` lists the project's protected paths, always in addition to the built-ins (`.github/workflows/`, `.github/actions/`, every CODEOWNERS location (`.github/CODEOWNERS`, `CODEOWNERS`, `docs/CODEOWNERS`, `.gitlab/CODEOWNERS`, `.gitea/CODEOWNERS`, `.forgejo/CODEOWNERS`, `.bitbucket/CODEOWNERS`), `.botvaerk/`, `toolkit/`):

```json
{"protected_paths": ["scripts/cut_release.py", "ops/", "scripts/check_", "deploy/*.yaml"]}
```

One matcher for every reader: an entry protects a path when the path starts with it (prefix) or matches it as a glob (`*` also crosses `/`). So `scripts/check_` covers every `scripts/check_*`, and `a.py` also covers `a.py.bak`.

Readers, always from a trusted copy and never the PR head: the merge bot and refresh-open-prs (default branch and the PR's base branch, both), and `build.protected-path-pure`, `build.ready-means-ready`, `validate.qa-tier` (deep, unless `risky_globs` is set) and `build.base-allowed` with `"base_paths": {"main": "protected_paths"}` (base commit). A missing file or key means the built-ins only; a config that cannot be read or is malformed stops the bot without merging. Malformed includes `"protected_paths": null` and an entry that can protect nothing (with `//`, or a `.` or `..` directory such as `./ops/`).

A check's own `protected_paths` or a `base_paths` list still replaces the default. `doctor.protected-paths` (reads the PR's proposed config and workflows) FAILs when such a list misses a top-level entry, and WARNs when it misses a built-in or a path from the deprecated workflow input `protected_paths` (still added by the bots), or when that input has entries that are not in the top-level list.

## Low-risk paths

`low_risk_paths` in `.botvaerk/config.json` lists paths that need no QA report:

```json
{"low_risk_paths": ["docs/**/*.md", "README.md"]}
```

Globs from the repo root: `*` stops at `/`, `**` is any number of folders. A change is low only when every changed file (both names of a rename) is a plain file on the list, and none is protected or risky (`docs/adr/` is risky). Files that instruct agents are never low, whatever the list says: anything in a folder that starts with a dot (`.claude`, `.github`, `.cursor`, ...) and `CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md`, `AGENTS.override.md`, `GEMINI.md`, `SKILL.md` in any case. The list is read from the base commit. Then the merge gate asks for no report (a trusted report that does not say PASS still fails), `validate.qa-report` is skipped without one (`validate.bugs-linked` is skipped whenever there is no report) and the QA queue sets no `qa:` label. All other checks run as before. Anything unreadable means not low. Size does not count for a listed change; with the list set, `validate.qa-tier` `deep_lines: 0` makes every other change deep. No key: nothing changes.

## Code host

The key `forge` in `.botvaerk/config.json` names the code host of the project; the default and today the only one is `github`: `{"forge": "github"}`. The environment variable `BOTVAERK_FORGE` wins over it. An unknown name is a config error. Checks that judge GitHub's own files or features are skipped on another host. See [`docs/forge-seam.md`](../docs/forge-seam.md).

## Checks that do not fit

A project lists a check that has no meaning for it under `does_not_fit` in `.botvaerk/config.json`, each with a reason:

```json
{"does_not_fit": {"ready.tenant": "We run no service, so there are no tenants."}}
```

The check is not run and is shown as SKIP with `does not fit this project: <reason>`. Use exact check ids (no globs). A value that is not an object, or a blank reason, is a config error. The config is read from the base commit, so a pull request cannot switch off a check for itself. Use a waiver instead for a check that is only broken for now.

## Params

- Every check: `{"skip_on_draft": true}` (default `false`) skips the check while the pull request is a draft (SKIP, "PR is a draft"). A value that is not `true` or `false` FAILs. A workflow that uses it must also run on `ready_for_review`, or a green run of the draft stays after the pull request is ready (see `.github/workflows/pr-own-checks.yml`).

- `build.base-allowed`: `{"allowed_bases": [{"head": "claude/*", "bases": ["main"]}, {"head": "dependabot/*", "bases": ["main"], "author": "dependabot[bot]"}]}`. An ordered list of rules; each has a `head` glob, a list of `bases` globs and an optional `author` (the PR author's login, so a rule cannot be claimed by someone else). The first rule whose head matches (and whose author matches, if given) decides: the base must match one of its `bases`, else FAIL. No matching rule = FAIL. Hard-coded, not configurable: a `claude/*` head never targets a `claude/*` base (no stacked PRs), even if a rule allows it. Default without `allowed_bases`: every head may target only `main` (legacy param `default_branch`, default `main`, still honoured). Config is read from the trusted root only, so a PR cannot widen its own bases. A leading `origin/` on the base (local context, `--base origin/main`) is ignored.
- `build.base-allowed` `base_paths` (optional per rule): `{"head": "claude/*", "bases": ["main", "docs-site"], "base_paths": {"docs-site": ["docs/*"]}}`, or the value `"protected_paths"` for the built-ins plus the top-level `protected_paths` (see above; a list must cover the same paths the merge bot refuses, or such PRs get stuck). When the PR base matches a key, the PR must change at least one file matching that key's globs, else FAIL (with the rule's optional `else_hint`). Known limit: a rename out of a matched path is judged by its new name only, so it fails (safe side). `*` matches `/`. Read from the trusted root only.
- `build.branch-age`: `{"branches": "claude/*", "warn_days": 1, "block_days": 3, "block_local": false}` (those are the defaults). `branches` is a glob or a list of globs on the head branch; other branches (release and sync PRs) SKIP. Age is now minus the earliest author date among the commits not on base (`pull_requests/{n}/commits`; locally `git log base..HEAD`). WARN above `warn_days`, FAIL above `block_days`; no such commit = SKIP. Runs on `pr` and `local`. In the local context (pre-push hook) it only WARNs unless `block_local: true` is set (`block_days` alone does not block locally). A non-numeric `warn_days` or `block_days` is a config error. Author dates can be rewritten (rebase keeps them, `--date` sets them), so it measures honest work, not a hostile one.
- `build.waiver-actor`: `{"labels": ["gate:waived"], "owners": ["<login>"]}` (defaults: that label, prefix match so `gate:waived:<check>` counts; `owner` from config.json, else the repo owner login). Both are lists; a bare string is a config error. For each such label on the PR or its linked issue the latest `labeled` issue event per thread must be by an owner, else FAIL naming who set it (a label removed and re-added by someone else fails). Runs on `pr` only. **Known gap:** an agent that acts with the owner's own token looks like the owner in the events; only a separate bot identity for agents closes this.
- `build.protected-path-pure`: `{"protected_paths": [...]}` (default: the built-ins plus the top-level `protected_paths`, the set the merge bot refuses; setting the param replaces it). WARN (never blocks, exit code stays 0) when a PR changes a protected path and also other files, so the owner sees mixed PRs. The merge bot is unchanged and still refuses protected paths.
- `build.root-files`: no params; opt in with `.botvaerk/root-files.json`, `{"allow": ["README.md", "src"], "block_blanket_staging": false}` (read from the trusted root; no file = SKIP). FAILs when the change adds or edits a file under a root entry that is not in `allow`, so list everything already at the root when you opt in. Deletions pass. A new root entry therefore needs the list changed in an earlier PR. The `botvaerk-guard` hook reads the same file.
- `build.workflow-names`: no params; opt in with `.botvaerk/workflow-groups.json`, `{"groups": ["PR", "Merge", "Release", "Build", "Env", "Chore", "Security", "Reusable"]}` (read from the trusted root; no file = SKIP). FAILs when a file in `.github/workflows/` has a `name:` that is not `"<Group>: <What>"` (quote it: it holds a colon; `<What>` starts with a capital or a digit) with a group from the list, when the file name is not the slug of the name (lowercase, `: ` and spaces become `-`) plus `.yml`, when a workflow whose only trigger is `workflow_call` is not in `Reusable`, or when another workflow is. The optional key `names` in the same file maps a workflow file name to its own display name (`{"release-cut.yml": "Create New Release"}`): that file may be named exactly so or by the convention; a workflow only triggered by `workflow_call` cannot use one. `names` are read from the change itself (the file is a protected path). FAILs too when `names` is not a map of text, a key is not a plain `*.yml`/`*.yaml` file name or has no such workflow, or a name is empty, multi-line or used twice (also by another workflow). Job ids and job names (the required check contexts) are not judged.
- `build.pipefail`: no params. FAILs when a changed workflow or composite action has a `run:` step that pipes a command into `tee`, `head` or `grep` without pipefail: GitHub's default shell is `bash -e`, so `check.sh | tee log` stays green when `check.sh` fails. A step passes with `shell: bash` (also as `defaults.run.shell`) or `set -o pipefail` before the pipe. Allowed without it: a pipe that starts with `echo` or `printf` (only filters such as `tr` or `sed` in between), `grep` as the answer to `if`, `while` or `until`, a `cat` that only writes out its heredoc, or `grep -q` followed by `&&` or `||`, a pipe followed by `|| true`, and a script that reads `PIPESTATUS`. It judges the whole of each changed file, so an old bad step shows up when the file is next changed, and not before. **Not seen:** pipes inside script files, Makefiles or a quoted command (`bash -c '...'`, `ssh host '...'`) or an unquoted heredoc; other right-hand commands (`jq`, `tail`, `sed`, `sort`, `cat`); failures lost some other way (`|| true`, `$( )` as an argument of another command, `set +e`, `continue-on-error`); `set -o pipefail` in a branch that does not run; Windows runners' default shell and shells other than bash and sh; a shell script it cannot read. A workflow file it cannot parse WARNs, and so does a job or step written in flow style (`{...}`). **Before adding pipefail** to a `head` or `grep -q` step: they stop reading early, so the command before them can end with 141 and fail a step that passed.
- `build.ci-green`: `{"ignore": [], "wait_minutes": 0}` (defaults). `ignore` lists check run names that are not judged. A check run concluding `failure`, `timed_out`, `cancelled`, `action_required`, `stale` or `startup_failure` FAILs. So does the newest run of a workflow that ended with one of these while none of its check runs did, a run without any job (broken workflow file) included; a failed ignored job explains its run (a cancelled run with a twin started in the same second is judged on the twin, as in the merge bot). A workflow run that is still unfinished counts as unfinished even when all its check runs are done, because a job behind `needs:` has none yet. The exception is a run with an unfinished ignored (or own gate) check run: that job explains it, so **put an ignored gate alone in its workflow**, or a later job of the same workflow is not judged. With `wait_minutes` above 0, when the only findings are unfinished check runs, the check fetches the head commit's check runs and workflow runs again every 30 seconds until all are finished, so its job reads "in progress" instead of failed. A failed run FAILs at once; time running out with runs still unfinished, or an API error while fetching again, FAILs. 0 judges once. Before you set it: the waiting job **holds a runner**, so on a small self-hosted pool it can starve the very jobs it waits for; two gates that wait on each other must `ignore` each other; the job's `timeout-minutes` must be larger than `wait_minutes`.
- `build.codeowners-complete`: no params. FAILs when a file the PR adds or changes has no owner in CODEOWNERS (`.github/CODEOWNERS`, `CODEOWNERS`, `docs/CODEOWNERS`, `.gitlab/CODEOWNERS`, `.gitea/CODEOWNERS`, `.forgejo/CODEOWNERS`, `.bitbucket/CODEOWNERS`; the first found wins; last matching rule wins; a rule without owners un-owns its files). Deleted files and old names of renames are ignored. The message names the unowned paths. No CODEOWNERS file at all FAILs. The check runs on the `pr` event only (not in the local git guard), so a project opts in by adding a CI step that runs it with `--only build.codeowners-complete`, once its CODEOWNERS owns every path. Patterns follow GitHub: a leading or inner `/` anchors to the root, a pattern without `/` matches at any depth, a trailing `/` is a directory, `*` and `?` stop at `/`, `**` crosses it. Matcher: `botvaerk_checks/lib/codeowners.py`. The file is read from the PR head, so a PR can add the rule for its new paths.
- `build.merge-bot-env-only`: `{"allowed_files": [{"file": ".github/workflows/merge-bot.yml", "jobs": ["queue", "watch"]}], "allowed_reusables": ["duroflex/botvaerk/.github/workflows/reusable-merge-bot.yml"], "environment": "merge-bot"}` (`environment` defaults to `merge-bot`, `allowed_reusables` to none; without `allowed_files` the check SKIPs, and a merge bot with `land_protected` then lands no protected-path PR; `[]` allows no job). Guards the environment that holds the merge bot's push App key: FAILs when a PR adds or changes a job not listed in `allowed_files` whose `environment` (string or mapping `name`, any case) is that name, is an expression or is otherwise not a literal name, or that passes it as `with.push_environment`. Any added or changed job, listed or not, also FAILs when its job-level `uses:` is neither `./.github/workflows/<file>` nor allowed by `allowed_reusables`. An entry there is either an exact `owner/repo/path@<40 hex sha>`, or, only for the toolkit's own reusables, a path without `@` (`duroflex/botvaerk/.github/workflows/<file>`). A path entry allows that reusable at any 40 hex sha that the API confirms is on the toolkit's `main` (no answer or an API error FAILs), and `with.toolkit_ref`, when the job sets it, must be that sha. List every toolkit reusable the repo calls this way, once: a re-pin then needs one PR. Other owners' reusables stay listed by exact sha. In every changed workflow and job, a changed toolkit pin (a 40 hex sha in a job-level `uses:` of `duroflex/botvaerk`, in `with.toolkit_ref` or in the `ref` of a checkout step of the toolkit) must be on the toolkit's `main` and not older than the one it replaces; only the PR's own change counts. A pin is changed when it differs from the pin in the same place in the file as it was where the branch started (the PR's patch applied backwards to the head), so a branch behind a re-pin is not failed for pins it did not touch. Without a patch that fits (GitHub leaves it out for large files and pure renames) every difference from the base copy counts. A changed sha fails when it is not confirmed to be on `main`, when it is a strict ancestor of the pin in the same place on the trusted base (without one there, in the start copy), or when the API cannot compare the two. A branch, tag, expression or missing ref in place of a sha fails too. A checkout step is the same place by its `with.path`, then its `name`, then its position. A place without a pin in either copy is compared with the pins of that reusable, or of checkouts, in the job, else in the file, and may repeat one. A changed toolkit checkout must write its `with` in block form. A listed job is judged by its shape. One that calls a reusable workflow may hold only `name`, `if`, `needs`, `permissions`, `concurrency`, `uses`, `with` and `secrets`, pass secrets by name (no `inherit`), keep `with.toolkit_ref` when the base job has it, and set it, if it has one, to the sha its `uses:` is pinned to (`main` for a local path). In one that runs steps itself, the check fails on a new remote step (`uses:` of an action the base job does not use that often, or a new ref that is not a 40 hex sha; a sha bump passes) and on a new or changed `run:` step that uses a secret (`secrets` or `github.token` in the step or in the job's or workflow's `env`/`defaults`). Against the base copy of the job it also fails when the `with:` of an `actions/checkout` step is added, removed or changed (so does adding, removing or reordering checkout steps that differ), and when a new or changed step (`run:`, local or remote `uses:`), or an existing one moved there, sits ahead of a `run:` step that uses a secret; a new 40 hex sha of an action alone is no change in either. The owner merges those. In a file named in `allowed_files`, a trigger under `on` that the base copy does not have fails; a file without a base copy may only be triggered by `workflow_run`, `workflow_dispatch`, `schedule` or `workflow_call`, and every remote step and secret `run:` in it is new. Re-pinning: change `uses:` and `toolkit_ref` together. For an exact entry, first add the new `uses:` value to `allowed_reusables` on the base branch (keep the old one). Not judged: the other `with` values, secret names, `if` and `permissions` of a listed call job; in a listed steps job, behind the last secret `run:` step, the `with` of an existing action other than checkout, local (`./`) steps and `run:` steps without a secret; in such a job also `runs-on`, `container` and the code a new sha points at; trigger filters and other workflow-level keys. So keep the allowed files protected paths. Workflows are read from the PR head with the strict reader of `botvaerk_checks/lib/rules.py`; a changed workflow it cannot parse FAILs. A job is left alone only when its text and the workflow's `env` and `defaults` equal the trusted base copy. Runs on the `pr` event; wire it as a CI step with `--only build.merge-bot-env-only` for early feedback. A merge bot with `land_protected` also runs it itself (params of the base branch's `.botvaerk/config.json`, workflows of the PR head) and refuses the PR on a finding, so a PR that edits its own CI job cannot get past it. Also keep the environment's deployment branches limited to `main`.
- `build.pr-area`: no params, no `area:` labels. An area is the CODEOWNERS rule that owns a file; a comment header `# area: <name>` names the area of the rules below it (until the next header), a rule outside a header is its own area named by its pattern. An area marked `(shared)` never counts (see Areas). FAILs when the PR's files span more than one area and the PR body has no line `Area override: <reason>` (non-empty reason); the message lists areas and files. CODEOWNERS (rules and headers) is read from the trusted base only. Files without an owner there are left to `build.codeowners-complete`. SKIPs without a CODEOWNERS file at the base.
- `build.area-claim`: no params, `local` event only. FAILs when a changed file is owned by an area that is neither the one claimed in this worktree (`areas claim`, see Areas) nor shared. Unowned files are left to `build.codeowners-complete`. CODEOWNERS is read from the trusted base only. SKIPs without a claim or without a CODEOWNERS file at the base.
- `build.pr-size`: `{"max_lines": 400, "max_files": 15, "generated_globs": ["*.lock"]}`. FAILs at `max_lines` or more changed lines, or more than `max_files` changed files. Files matching `generated_globs` or marked `linguist-generated` in `.gitattributes` (last matching line wins; read from the root `.gitattributes` of the trusted root) count for neither. Without a full base checkout (the local run, or a sparse checkout without that file) `linguist-generated` marks do not apply; use `generated_globs` there.
- `any.context-lint` (weekly, local; facet `tree`): lints the `*.md` files of the repo. `{"deprecated_phrases": ["old term", {"phrase": "old name", "reason": "renamed to X", "ignore_paths": ["docs/history/*"]}], "ignore_paths": ["CHANGELOG.md"], "ignore_targets": ["gen/*"]}`. Rule 1: a case-insensitive substring match of a deprecated phrase is reported as `file:line` with its reason (no phrases configured = the rule passes). Rule 2: dead paths. Backticked tokens that look like repo paths (contain `/`, no spaces, none of `<>{}*$|()[]=,;`, not URLs) and relative markdown link targets are checked; a `#anchor` or `:line` suffix is dropped. Backticked tokens resolve from the repo root and count only if their first segment is a top-level entry of the tree (so prose like `a/b` is ignored); a backticked path is also alive if it exists relative to the doc's directory; link targets, reference definitions (`[r]: target`) and `href`/`src` attributes resolve relative to the file's directory, `../` is normalised, and a link that escapes the repo root is a finding (a root-absolute `/x` link is skipped). Inline code is not scanned for links. A path exists if it is a tracked file or a directory containing one. Fenced code blocks (any indentation; closing fence must use the same character, at least as long, no info string) and 4-space indented code blocks outside lists are skipped for rule 2. `ignore_paths`, `ignore_targets` and `deprecated_phrases` must be lists; a wrong shape or a null entry is reported as a finding instead of crashing. A line containing `lint:allow` (for example `<!-- lint:allow -->`) is exempt from both rules. `ignore_paths` (globs of `.md` files) applies to both rules, `ignore_targets` (globs, matched against the path as written and as resolved) to rule 2 only. PASS without findings; FAIL with one sentence per finding (at most 50, the last says "and N more"); SKIP when the tree is empty. Generated or gitignored files that docs mention are not tracked, so list them in `ignore_targets`.

## Waivers

Only the owner can waive, in two ways. A WAIVED result always shows the reason.

- `.botvaerk/config.json`: `{"owner": "login", "waivers": {"<id or glob>": "<reason, issue #>"}, "params": {"<id>": {}}}`. Unknown top-level keys are ignored, with a one-line `note:` on stderr.
  - `params["build.changelog-fragment"]`: `fragments_dir` (default `changelog.d`) and `enabled` (default `true`). A child repo without changelog fragments sets `{"enabled": false}`; the check then returns SKIP with the finding "changelog fragments are not used in this repo (params.enabled=false in .botvaerk/config.json)". It is read from the owner's trusted config, so a PR cannot flip it.
- Label `gate:waived` (all checks) or `gate:waived:<id>` set by the `owner` login (checked on the label event actor). Labels set by anyone else are ignored and noted in the evidence.

**Label policy.** `any.labels-allowed` fails a PR or linked issue with a label that is not in `.botvaerk/labels.json` (read from the trusted base). The file is a list of `{"name", "reader", "prefix"}`: `reader` names the file that acts on the label (missing = config error), `prefix: true` allows a family such as `gate:waived:`. Without the file the check SKIPs, so a project opts in by adding it. `scripts/labels_prune.py` lists (`--dry-run`, default), deletes (`--apply`) or checks (`--check`, exit 1) repo labels not on the list. A PR that changes the file also has its own copy validated (errors only). No check reads `area:` labels: `ready.tenant` and `ready.guardrails` apply when the issue body has a line `Areas: multi-tenant` / `Areas: ai` (comma separated; lines in comments and code fences do not count; params `tenant_area`, `ai_areas`), and the flow report classes finished work by `class:*`, else `bug`, else the repo default.

## Doctor and the manifest

**Rules alive (`any.rules-alive`).** A project declares the rules it agreed on in `.botvaerk/rules.json` (schema `schema/rules.v1.json`, no keys besides `rules`). Per rule: `id`, `role` (exact role id), `decision` (required: a link, an ADR path such as `docs/adr/0003-x.md` that exists, or the explicit `"none-recorded"`, which is a WARN), `enforced_by` (`{"check": id}` and/or `{"workflow": path}`; every one named must hold), `evidence_run` (a real run, `https://github.com/<owner>/<repo>/actions/runs/<id>`; placeholders like `<owner>` fail), `run_posted_at` (link where that run link was posted), `last_run` (`YYYY-MM-DD`, or an ISO timestamp, read in UTC; a future date fails), `max_age_days` (1 to 365; default param `default_max_age_days`, 30), and optional `decided_on` / `run_posted_on` (dates: the run and the posting must not predate the decision).

- **The file is read from the base commit** (the trusted root, like config and profile), never from the PR head. A PR that deletes, empties or edits it is still judged by the old file; `build.rule-change-notice` lists the change for the owner. A missing file FAILs when the trusted manifest mentions `any.rules-alive` / `rules.json` or params say `required: true`; otherwise the check SKIPs and says why. An empty `rules` list FAILs.
- **Wired:** the base commit's workflow files are read strictly, and a `{"check": id}` counts as wired only through one of two structured forms; everything else is not wired (fail closed). (1) A job that `uses:` exactly `<owner of this repository>/botvaerk/.github/workflows/reusable-toolkit-pr.yml@<40-hex sha>` (the local `./.github/workflows/reusable-toolkit-pr.yml` when the repository is botvaerk itself), with `with.toolkit_ref` equal to that same sha and `with.event` an event the check handles (default `pr`); `with` may hold nothing else (the workflow has no `only` input, it runs every check of the event, so `with.only` is refused). A `toolkit-v*` tag is mutable and is not accepted. For one release (0.15.x) the old remote path `.github/workflows/toolkit-pr.yml` (before 0.14.0) counts too, so a PR that moves the pin is not judged unwired by its old base; from 0.16.0 only the new path does. No other workflow (such as `reusable-toolkit-doctor.yml` or `release-toolkit-tag.yml`) counts. (2) A step whose `run:` is ONE line of exactly `python3 -P -m botvaerk_checks run --event <ev> --only <id> --context github --trusted-root <R>` (`-I` also counts in place of `-P`), plus optional known flags (`--repo --pr --base --body-file --stage --data-root --format`) and `env`/`VAR=x` prefixes (none of `PATH`, `ENV`, `BASH_ENV`, `LD_*`, `PYTHON*`, `GH_HOST`). `<R>` must be an absolute path or `"$RUNNER_TEMP"` (with plain sub-folders); `.`, `$GITHUB_WORKSPACE`, relative paths, `..` paths, the head and the workspace itself are refused (`${{ runner.temp }}` is an expression and is refused too: use `$RUNNER_TEMP`). Flag values are plain words, or one `$VAR` in double quotes (an unquoted `$VAR` is refused). No `;`, `&`, `|`, parentheses, braces, backticks, `$(`, redirects, backslash, other quotes or globs; no `--help`, `--fixture`, `--context` other than `github`, repeated `--event`/`--only`; and a multi-line `run: |` block counts only when it holds that one command line. For both: the job and step have no `if` (or exactly `true`; any expression, including `${{ true }}`, is not statically true), no `continue-on-error`, no `shell` (also not in `defaults.run`), no `env:` map (workflow, job or step) that sets `PATH`, `BASH_ENV`, `PYTHON*`, `LD_*` or `GH_HOST`, and the workflow has a trigger that runs the event: `pull_request`, `pull_request_target`, `merge_group` or `workflow_call` for `pr`; `schedule`, `workflow_dispatch` or `workflow_call` for `weekly`. The YAML reader refuses several documents, tab indentation, duplicate keys, anchors, aliases and tags, flow-style steps, escapes in double-quoted scalars, quoted keys that are not one plain word (letters, digits, `_`, `.`, `-`, no backslash, so `"\x69f"` never passes for `if`) and a scalar that continues on the next line. Not verified: what `python3` or `PYTHONPATH` resolve to on the runner, earlier steps, branch, path and `types:` filters of the trigger (`pull_request: types: [closed]` still counts), an empty `strategy.matrix`, a workflow whose only trigger is `workflow_call` (no one may call it), `needs`/`environment` gates.
- **Verified runs (what is and is not checked).** With a GitHub context (`--context github`, token): `evidence_run` must be a run of THIS repository (a run of another repo fails), exist, have concluded `success`, belong to the enforcing workflow and have run on the `last_run` date; `run_posted_at` must be an issue, PR or ADR link of this repository whose body, a comment or text holds the `evidence_run` link, and it must be the decision thread itself or a thread the decision links to (`#N` counts). Not verified: that the run really exercised the rule, who wrote the comment, or that a comment was not edited. The run lookup needs the token to have `actions: read` and the thread lookup `issues: read` / `pull-requests: read`; `reusable-toolkit-pr.yml` grants the last two but NOT `actions: read` yet (adding it is a workflow change, which goes to main for the owner, not into a toolkit release). Without it the lookup is refused and the check reports UNVERIFIED rather than crashing.
- **UNVERIFIED is not a pass.** Offline (fixture, local, no token) none of the above is looked up, only the link syntax (and `run_posted_at` must still be a GitHub issue, PR or markdown link). The evidence says `UNVERIFIED (OFFLINE)` and the status is WARN, unless the trusted config sets `params: {"any.rules-alive": {"allow_unverified": true}}` (the evidence still says UNVERIFIED). A blocking flag still FAILs.
- **Params (trusted config only; a PR head cannot set them):** `default_max_age_days` (1..365, default 30), `required` (true: a missing rules file fails), `allow_unverified` (bool, default false), `report_only` (bool, default false).
- **`report_only` is a temporary state.** With `params: {"any.rules-alive": {"report_only": true}}` every result that would be a blocking FAIL for rule flags is returned as WARN instead, with the leading finding `REPORT ONLY: n flag(s) would FAIL` (n counts the blocking flags); findings, evidence and the per-role liveness line are unchanged, the step summary shows the same line, and the run exits 0 (the engine exits 1 only on FAIL). Only rule flags are downgraded: a parse error, an empty rules list, a missing file that is in use, a missing trusted root and a non-bool `report_only` still FAIL. Use it to roll rules out without blocking, never as a resting state: the project records why, who owns it and the removal date next to it in `.botvaerk/config.json` as an extra key in the same params object (`"report_only_reason": "<why>; owner <name>; remove by YYYY-MM-DD"`; params keys the check does not know are ignored, and `waivers` is not used because a waiver skips the check altogether) and removes `report_only` by that date.
- **No trusted root:** when a rules file exists in the head but no `--trusted-root` was given, the check FAILs (the PR's own rules would judge themselves). The runner already refuses `--event pr` without one.
- A rule with `"decision": "none-recorded"` makes the check WARN (it never blocks), and the flag shows in the per-role liveness. `doctor` adds `doctor.role-liveness` (SKIP without the file) with the same judgement, minus the run lookup.

**Mutation (`build.mutation`).** Inert until the trusted config sets `params: {"build.mutation": {"enabled": true}}`: until then it SKIPs with that message, so a project without a mutation job is not broken. Enabled, it judges the mutation score of the changed Python lines only: PASS "n/a: no changed code" when the PR changes no non-test Python (test files are found by path component: a `tests/` or `test/` folder, `test_*.py`, `*_test.py`, `conftest.py`) or only deletes it; FAIL below `threshold` (whole number 1 to 100, default 80); FAIL when there is no trustworthy tool result. `exclude_globs` replace the test defaults but every pattern must name a test path (a `test`/`tests` folder segment, or a file name starting `test_` or ending `_test.py`); anything that could match all code (`**.py`, `*py`, `?*.py`, `*.py*`) is a config error.

The report is **never self-attested** and the environment is not consulted (PR code could set a variable). A SEPARATE CI job produces it: it runs the mutation tool on the PR and uploads the report as an artifact; the judging job lists it under `needs:`, downloads the artifact to an absolute path outside the checkout, and the TRUSTED config (`.botvaerk/config.json` on the base commit) names that path in `params.build.mutation.report_path`. The path must be absolute, must not be a symlink, and after resolving symlinks must not lie in the checkout, the trusted root or the data root. A `mutation-report.json` committed in the PR is refused. When the report has `"mutants": 0` it must also carry `"mutable_lines": M`, the number of changed lines the tool can mutate (one of its mutation operators applies to the line). Lines it cannot mutate are not only docstrings, comments and blank lines: depending on the tool's operators they can also be strings, imports or other code, so those changes are judged by the tests and QA alone. `0` is PASS ("no mutable lines changed: the tool has no mutation operator for any changed line", with the count from optional `"non_mutable_lines"`), anything else (M above 0, field missing, `total_candidates` above 0, `"capped": true`, an `error` key with any value even empty or null) is FAIL. The `error`, `capped` and line-count checks also apply when there are mutants. The report must hold `{"scope": "changed-lines", "head_sha": "<PR head sha>", "files": [<every changed non-test .py file it covered>], "mutants": N, "killed": K}`; another sha or a missing file FAILs. Example (the second job runs with the base checkout's toolkit; the mutation job runs PR code and gets no token):

    mutation:
      steps:
        - run: python3 tools/mutate_changed.py --base "$BASE_SHA" --head "$HEAD_SHA" --out report.json   # your tool
        - uses: actions/upload-artifact@<sha>
          with: {name: mutation-report, path: report.json}
    judge:
      needs: [mutation]
      steps:
        - uses: actions/download-artifact@<sha>
          with: {name: mutation-report, path: ${{ runner.temp }}/mutation}
        # trusted-base/.botvaerk/config.json: {"params": {"build.mutation": {"enabled": true, "report_path": "<RUNNER_TEMP>/mutation/report.json"}}}
        - run: python3 -m botvaerk_checks run --event pr --only build.mutation --context github --repo "$REPO" --pr "$PR" --trusted-root "$GITHUB_WORKSPACE/trusted-base" --data-root "$GITHUB_WORKSPACE/head"

**Residual risk, stated plainly.** If the PR's code runs in the same job as the judge, or in the mutation job itself, it can still write a report that claims whatever it likes. The head-sha binding, the covered-files list, the separate `needs:` job and the path rules make forging a deliberate act (and a visible diff in the tool), not an accident; they do not make it impossible. Botværk itself does not run `build.mutation` in CI.

**The tool that writes the report** ships in the toolkit: `python3 toolkit/botvaerk_mutate.py --base <sha> --head <sha> --out /abs/report.json [--repo DIR] [--test-cmd CMD]`, stdlib only, run from the base checkout. `CMD` (default `python3 -m unittest discover`, run without a shell from the root of a throwaway clone at head) must be green on the unmutated head; `{file}` is replaced by the mutated file, so a project's own script can pick the tests. `--max-mutants` (150) and `--max-seconds` (1500) cap the run. Exit 0 = report written, 2 = usage or git error, 3 = red baseline. Its operators: comparisons (flip, boundary, int constant +-1), `and`/`or`, `+ - * / //`, augmented assignment, other number constants +1, `True`/`False`, `return x` to `return None`, negated conditions, removed `not`. A mutant is the original file with only the mutated text replaced, so the shebang, comments and layout stay; a changed file where that cannot be done puts an `error` in the report. **String constants have no operator, on purpose:** most are messages, keys, help text and docstrings, where a changed text is equivalent or caught only by a test that repeats the wording; a string-only change counts in `non_mutable_lines` and is judged by tests and QA. A project may still use its own tool that writes the same report.

`doctor` checks a project against its own declaration. No list of project parts lives in the toolkit, so projects of any shape can use it.

**Role coverage (`doctor.role-coverage`).** For each role (`roles.py`) doctor looks for a scheduled job (a weekly check run by a workflow on `schedule`) and a gate (a `pr` or `stage-move` check run by a workflow). Nothing new to declare: a check counts for its owner role when a workflow step runs it (`botvaerk_checks run --event ... [--only ...]`, or a job calling `reusable-toolkit-pr.yml`), and a rule in `.botvaerk/rules.json` counts for its role, through its `enforced_by` check or workflow (`schedule` trigger = scheduled job; `pull_request`, `pull_request_target` or `merge_group` = gate). A missing one is a WARN, never a FAIL, and without `rules.json` the row is SKIP. This reads that a job exists, not that it works (`if:` and `types:` filters are not judged); that proof is `any.rules-alive`. A scheduled job that reaches the engine through another reusable workflow is not seen: name the caller in a rule.

    python3 -m botvaerk_checks doctor [--root DIR | --trusted-root DIR --data-root DIR] [--event pr|local|dispatch] [--manifest PATH] [--repo OWNER/NAME] [--format md|json]

Exit 0 = all pass (SKIPs are listed with their reason), 1 = a FAIL, 2 = usage, config or manifest error. `--repo` lets doctor read the default branch's required status checks (read-only `gh api`); without it, or without access, that part reports SKIP with the reason. `--skip-status-checks` skips parts that need the token (SKIP, with the reason); `--only-status-checks` runs only those and executes no project code. The reusable workflow `.github/workflows/reusable-toolkit-doctor.yml` uses both: project code runs in the first step with no token, the token goes only to the second. The toolkit version is always the commit the workflow is called at (`job.workflow_sha`); there is no input to override it, and `workflow-pin` fails a caller that passes `toolkit_ref`.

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
    {"kind": "workflow-pin", "path": ".github/workflows/botvaerk-pr.yml", "uses": "duroflex/botvaerk/.github/workflows/reusable-toolkit-pr.yml"},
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
| `check-module` | path | a module in `.botvaerk/checks/` loads, every id starts with `project.`, each check has an owner role (a missing one is one FAIL row) and returns a Result on an empty context. Doctor never imports project code in its own process: the module runs in one subprocess that writes its result (findings, check ids, owners) to a private file; those ids feed inventory coverage. Stdout and stderr of the child are discarded |
| `workflow-pin` | path, uses | the workflow has `uses: <uses>@<40-hex sha>` (block or flow style) and no `toolkit_ref`; all workflow-pin parts pin the same SHA |
| `test-job` | workflow, job, level | the workflow defines that job id |
| `required-status-check` | name | the default branch requires that status check |
| `codeowners` | path, pattern, owner | the CODEOWNERS file at `path` has a non-comment line starting with `pattern` that lists `owner` (exact token, e.g. `@duroflex`); one part per protected pattern. Use it for `/.github/workflows/` and `/.botvaerk/`: workflow files come from the PR head (design 3a), so the owner must be code owner. GitHub enforces this only when code-owner review is required, which doctor cannot make true; turn that on in branch protection |

`not_used` maps `"<kind>:<name>"` to a reason for a default part the project deliberately omits. Doctor accepts it and lists it in the report. Keys need a known part kind (or `inventory`) and must not also be declared in `parts`. A step in `data/inventory.d/` (loaded with `botvaerk_checks.inventory.load()`) needs a registered check, or an owner waiver in `config.json`, only for stages the manifest marks as used (and stage `any`). If the inventory is missing or unloadable, doctor FAILs ("inventory missing or unreadable"), unless `not_used` has `"inventory:coverage"` with a non-empty reason; then it reports SKIP and shows that reason. When the inventory loads fine, that line is stale and doctor FAILs ("stale not_used inventory:coverage: the toolkit now ships an inventory; remove the line"), so the switch cannot hide coverage once it works. Report ids are unique (a repeated part gets `#2`, ...).

### Add a part kind

Add `botvaerk_checks/parts/<kind>.py` with `KIND = "my-kind"`, `FIELDS = ("field", ...)` (required text fields) and `validate(part, root) -> list[str]` (one plain sentence per finding, saying how to fix; empty = pass). Optional: `validate_group(parts, root)` for rules across all parts of the kind, raise `parts.Skip("reason")` when the facet cannot be read, and set `NEEDS_TOKEN = True` if the validator reads a remote API (it then runs only in the token step, never beside project code). `root` offers `read`, `exists`, `profile`, `config`, `project_check_dir`, `required_status_checks()`. The registry finds the file; no existing code changes. Add a test with a PASS and a FAIL case.

### Versioning

The manifest schema is additive within a major version: old manifests keep passing on newer toolkits of the same major. A new part kind = a new file and a minor bump of `VERSION`. A manifest with a newer major (`botvaerk-manifest/2`) is refused with "needs a newer toolkit", never passed silently. Unknown top-level keys, unknown stages and unknown `not_used` kinds say "if this manifest was written for a newer toolkit, update the toolkit ref". `--migrate` exits 2: only v1 exists, so there is nothing to migrate.

## Inventory

`data/inventory.d/<id>.json` (one JSON file per row) lists every always-do step per stage and which check covers it. Each file holds one row object and its name must equal the row `id`; the schema marker (`botvaerk-inventory/1`) lives in the loader, not in the files. A new check adds a new file and edits no shared one, so parallel PRs never conflict. Load all rows with `botvaerk_checks.inventory.load()`, which validates one object per file, id/file-name match and unique ids, and returns rows sorted by `id` (ASCII). Keys: `id` (`<stage>.<name>`, unique), `stage`, `kind` (`D` deterministic, `J` judgement, `external`), `check` (check id, null for J and external), `stamp` (check that verifies a J artifact), `planned`, `step`. Every registered check must appear in at least one row. When your PR registers a check, add `data/inventory.d/<stage>.<name>.json` (or flip an existing row to `planned: false`); `tests/test_inventory.py` fails with "mark planned=false" or "registered checks without an inventory row" until you do. Project-only steps live in the child repo, not here.

## Release report

`botvaerk_release` (stdlib only, read-only) turns the PRs of a release into a plain-words report for the approver: what needs attention, what changes for users, QA and check evidence, effort, what to watch after deploy. `PYTHONPATH=toolkit python3 -m botvaerk_release report --repo owner/name --prs 1,2,3`; config key `release_report` in `.botvaerk/config.json`. See [`docs/release-report.md`](docs/release-report.md).

## Hotfix

`.github/workflows/reusable-hotfix.yml` cherry-picks one merged PR, or several dependent ones in order, from `main` onto the live `releases/*` branch, runs the named heavy workflows once and fast-forwards the branch and `release` only when all are green. Rules in `botvaerk_release/hotfix.py`; how to call it: [`docs/hotfix.md`](docs/hotfix.md).

## Release cut

`.github/workflows/reusable-release-cut.yml` creates `releases/<date>` from a commit of `main` and fast-forwards `release` to it, only when the named checks are green on that commit. This repository calls it as "Create New Release". Owner setup and limits: [`docs/release-cut.md`](docs/release-cut.md).

## Package mirror

`botvaerk_packages.py` (stdlib only) lists the files that `package-lock.json` and hash-locked requirements files pin, downloads them, and runs `npm ci` or `pip install` from a folder or a GitHub release, refusing anything that does not match the lock. `python3 toolkit/botvaerk_packages.py plan package-lock.json requirements.txt`. See [`docs/package-mirror.md`](docs/package-mirror.md).

## Trust boundary

In CI a PR must not judge itself. `run --event pr` requires `--trusted-root DIR` (the base checkout) and exits 2 without it. With `--trusted-root`, project checks (`<trusted>/.botvaerk/checks`, overriding `--project-checks`), `config.json` and `profile.md` are read only from there and replace whatever the context supplies; a missing `config.json` means built-in defaults, no waivers, owner "". `--data-root DIR` (the head checkout) is handed to the context loader as data; no code under it is ever imported. A PR that changes rules is judged by the old rules; `build.rule-change-notice` lists such files in its evidence. The git-guard keys `allowed_types`, `branch_prefix`, `protected_branches` are accepted in `config.json` and ignored by the engine.

`--context local` without `--trusted-root` builds its own trusted root: `.botvaerk/` as of `git merge-base <--base, default origin/main> HEAD`, exported to a temp dir (empty = built-in defaults when the merge-base has none) and removed afterwards, so a waiver added in the working tree never applies. `GitHubContext.config`/`profile` are built-in defaults (never read from the PR head); `read(path)` stays head-based, data only. `--context forge` is the neutral name for the same context, read from the plug-in that `BOTVAERK_FORGE` names (default `github`; a wired step still says `--context github`). A failed read of the host (`ForgeError`) exits 2 as `error: ...`.

Context shapes (github): `check_runs` are the raw GitHub check-run dicts (id, name, status, conclusion, started_at, completed_at, check_suite, details_url, app). `comments` are `{user, author_association, body, created_at, url, source}` with `source` `pr` or `issue`. `labels` is the union of PR and linked-issue label names. The linked issue is the branch number, else the first `Closes/Fixes/Resolves #N` in the PR body (branch wins).

    python3 -m botvaerk_checks run --event pr --trusted-root trusted --data-root head --context github

## Releasing the toolkit

Bump `toolkit/VERSION` (`MAJOR.MINOR.PATCH`) in your PR. A toolkit release PR changes only `toolkit/VERSION`, its changelog fragment and docs, never workflow files, because GitHub requires the `workflows` permission to tag a commit that carries workflow changes, and `GITHUB_TOKEN` cannot have it (evidence: run 48738219159, header `x-accepted-github-permissions: ...workflows=write`). When it merges to `main`, `.github/workflows/release-toolkit-tag.yml` creates the tag `toolkit-vX.Y.Z` at the last commit that changed `toolkit/VERSION` (logic and tests: `scripts/toolkit_tag.py`). If the run failed or was skipped, start the workflow by hand (Actions, "Release: Toolkit tag", Run workflow on `main`) to back-fill the tag. It never moves an existing tag and fails if the tag exists at another commit. If creating the lightweight tag fails, the job first reads the tag again (a create can half-succeed: same commit counts as done, another commit fails with no side effects). If it is still missing, the job repeats the request with `gh api -i` and prints the HTTP status line, `x-accepted-github-permissions`, `x-github-request-id`, `x-ratelimit-resource` and the body (the token is masked). Only when that status is exactly 403 does it try two fallbacks in order (any other status, such as 422 or 5xx, fails with the evidence and no fallback): an annotated tag object plus a ref to it, then a pre-release `toolkit vX.Y.Z` (which creates the tag as a side effect). The ref is read again after each failed fallback too, so a half-succeeded annotated ref (for example 422 "Reference already exists" with the tag now at the intended commit) counts as created and never goes on to the release. Every failure writes a job summary line. It checks that the tag then resolves to exactly the intended commit, deletes nothing, and writes the method used to the job summary. Every 403 on the refs call prints a hint; a possible cause is that GitHub refuses refs that point at a commit carrying `.github/workflows` changes when the token lacks the `workflows` permission (`GITHUB_TOKEN` never has it): tag a commit without workflow changes, or use a GitHub App / fine-grained token with `workflows:write`. Child projects pin the tag's full commit SHA (`uses: duroflex/botvaerk/.github/workflows/reusable-toolkit-doctor.yml@<sha>`), not the tag name.
