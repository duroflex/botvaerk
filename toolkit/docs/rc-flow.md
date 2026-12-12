# RC flow: batch branches, release candidates, main

A reusable release flow for a repo where agents open many small PRs and the owner wants to review only the release PR.
Standard library Python plus GitHub Actions, no third-party dependencies, no pins of its own.

```
claude/<type>-<issue>-<topic> --bot--> batch/<outcome-issue>-<topic> --bot--> rc/<yyyy-mm-dd> --owner--> main
```

| Step | PR | Who merges | Gate |
|---|---|---|---|
| 1 | `claude/*` -> `batch/<issue>-<topic>` | merge bot | the project's required checks, the merge gate (incl. independent QA report), label `merge:ready` |
| 2 | `batch/*` -> `rc/<date>` | merge bot | opened by **cut rc** only for a batch whose outcome issue has every sub-issue closed; the gate reads the sub-issues again |
| 3 | `rc/<date>` -> `main` | **the owner only** | the rc workflow finished and published the pre-release `rc-<date>` with its report | 
| after | `main` -> each open `batch/*` | merge bot (merge commit) | opened by **sync batches** after an rc landed; merged batches and the rc branch are deleted |

Rollback: revert the rc's squash commit on `main`.

## What is in the box

Scripts are the package `toolkit/botvaerk_rc/` (run as `PYTHONPATH=toolkit python3 -m botvaerk_rc.<module>`); reusable
workflows are `.github/workflows/rc-*.yml` (`on: workflow_call`).

| Script | Reusable workflow | What it does |
|---|---|---|
| `cut_rc` | `rc-cut.yml` | creates `rc/<date>` from `main` (idempotent) and opens a `batch/* -> rc/<date>` PR, labelled `merge:ready`, for every batch whose outcome issue has all sub-issues closed (REST sub-issues API, never a label; zero sub-issues or an API error = not ready). Then dispatches `check_workflows` on the batch branch. |
| `sync_batches` | `rc-sync-batches.yml` | on a push to `main`: proves the push is a merged `rc/*` PR (anything else does nothing, a failed lookup fails the run), deletes the batches that went into it (only if their tip is still the merged head) and the rc branch, and opens a `main -> batch` PR with `merge:ready` for every other batch. A merge conflict opens an issue naming the outcome issue instead of the label. Never rebases or force-pushes. |
| `merge_gate` | `rc-merge-gate.yml` | the merge-time rules the check engine does not cover: `batch/* -> rc/*` needs all sub-issues closed; `claude/* -> batch/*` needs an independent QA report (optional, `require_qa`). The workflow first runs the engine's `build.base-allowed`. |
| `rc_plan`, `rc_publish` | `rc-build.yml` | validates the rc ref and the part list and pins the commit; runs the caller's parts on the rc commit with a read-only token; publishes the report, the pre-release `rc-<date>` and the `rc/<date> -> main` PR. |
| `gh_dispatch`, `gh_rest` | | start the required workflows on a PR the bot opened itself; a tiny `gh api` wrapper that tests replace by a fake. |

### Why the bot dispatches workflows

PRs and pushes made with the Actions `GITHUB_TOKEN` start no workflows (a GitHub rule, against loops). So the PRs that
`cut_rc` and `sync_batches` open get no `pull_request` run, and a merge by the merge bot triggers nothing. The scripts
therefore **dispatch** (`workflow_dispatch`) the workflows listed in `check_workflows` on the PR's head branch, and the
merge bot counts those runs when its caller sets `accept_dispatch_runs: true`. The router below does the same for the
post-merge step. Consequences:

- every workflow in `check_workflows` needs a `workflow_dispatch` trigger **on the head branch** (the file there is the one that runs). A missing file or trigger is reported as `FAILED` in the PR comment and fails the run: the merge bot would wait forever for a check that never started.
- a workflow that judges one PR (the merge gate) is also listed in `pr_input_workflows`: it gets the input `pr` and must name the PR in its display title (`run-name: ... #<N>`), so two PRs sharing a head SHA (two sync PRs share `main`) are not mixed up.
- batch branches cut before the `workflow_dispatch` trigger landed in `repo-checks.yml`, `changelog-fragments.yml` and `secret-scan.yml` lack it on the head branch and must have `main` merged in first, or the dispatch is reported as `FAILED`.
- **Waking the merge bot.** Runs started with `GITHUB_TOKEN` (these dispatches) fire no `workflow_run` event, so a bot-opened PR would never be looked at again. The merge bot caller therefore also has a `schedule` (every 30 minutes, a best-effort backstop; dispatch only from the default branch) and a `workflow_dispatch` (optional input `pr`) trigger: the bot then sweeps every open PR labelled `merge:ready` (or just `pr`); a PR whose checks still run is a silent wait (every bot run sweeps, see below). A `pull_request` run that completed with conclusion `failure` and zero jobs (a parked run that GitHub turned `failure` after its PR closed, listing other PRs too) never counts, so it cannot hide the dispatched runs.
- **What counts as a bot-started run.** With `accept_dispatch_runs`, a `workflow_dispatch` run counts only if its `actor` is `github-actions[bot]`. GitHub's `actor` is the user that started the **initial** run and never changes; `triggering_actor` is the user of the **latest attempt**, so it differs only after a re-run, and a re-run reuses the original ref, head sha and inputs and runs with the privileges of `actor`. So: `actor` = bot and `triggering_actor` = bot counts; `actor` = bot and `triggering_actor` = a human counts **only when `run_attempt` > 1** (a person clicked "Re-run failed jobs" on a run the bot dispatched, nothing that is judged changes); `actor` = bot and a human `triggering_actor` on attempt 1 does not count; a human `actor` never counts, not even when the bot re-runs it (a human with Actions write could dispatch a fake run), and a run without `actor` never counts. Without this a successful re-run is ignored and the bot refuses with "was never reported".
- **Every bot run sweeps.** All runs of the merge bot share one concurrency group: GitHub keeps one running and ONE pending run, and a newer run replaces the pending one. So a narrow run (a `workflow_run` for one PR) could replace a pending full sweep and leave a green PR unevaluated until the next wake. Therefore every run (`workflow_run`, `labeled`, `schedule`, `workflow_dispatch`, with or without `pr`) evaluates the event's own PR(s) first and then all other open `merge:ready` PRs, deduplicated, so whichever run survives covers everything. Waits stay silent, refusals remove the label before commenting, and one PR failing does not stop the others (an error on a swept-in PR is a warning, an error on the event's own PR fails the run). Cost: a PR that was only swept in (the event did not name it) reads the runs of its head sha first; when a latest in-scope run is still queued or running (and no latest run has finished unsuccessfully), or no run exists yet, it is a silent `wait` after that one read (the PR read of the sweep is the second): no jobs, files or repository reads. It never returns `merge` from that path, and a swept-in PR with a completed failed run is still evaluated in full and refused. The event's own PR(s) are always evaluated in full. The `/repos/{repo}` object is read once per bot run. A fully evaluated PR costs about 5 reads plus one per workflow (PR, runs, jobs per latest run, files; the repository read is shared). A run evaluates at most 10 PRs for an event run (`workflow_run`, `labeled`) and 25 for `schedule` / `workflow_dispatch` (the event's PRs always, the rest oldest first); with more it prints a `::warning::` naming the PRs left out, they are taken by the next run. A listing failure is fatal only for a pure sweep; an event run warns and judges its own PRs.
- **API budget.** `GITHUB_TOKEN` allows 1000 REST requests per hour per repository, shared with the gate, the dispatchers and the security artifact lookups. Measured in voresborn since 2026-12-11: 942 bot runs, 218 of them executed the script, peak 23 executed runs in one hour. Estimate: wakes/hour x reads per run = 23 x (8N + 3) for N labelled PRs fully evaluated (3 required workflows, about 8 reads per PR), about 990/hour at N = 5, so full evaluation of every swept PR would exhaust the hour. With the cheap path a waiting swept-in PR costs 2 reads (runs + PR), so the same peak is 23 x (2N + 3), about 300/hour at N = 5 when all swept PRs wait (only the PRs that are finished or failed cost the full 8), and the caps bound the worst case. Once the limit is hit every PR of every run is an `error` until the hour resets, so the budget matters more than the extra sweep.
- **Alternative, not adopted: `queue: max`.** GitHub concurrency can queue up to 100 pending runs (`queue: max`) instead of the default `queue: single`, which cancels and replaces the one pending run. With it the event runs could stay narrow and the sweep would not be needed on every run. Not adopted: it must first be verified that `queue` is accepted on job-level concurrency inside a reusable workflow, and it changes the shared concurrency group of every caller. Dad can decide on it separately.
- a dispatched run is skipped when a `pull_request` or `workflow_dispatch` run for that head SHA, branch (and PR number) already exists.
- Botvaerk's own `repo-checks.yml`, `changelog-fragments.yml` and `secret-scan.yml` take the input `pr` like the gate (`run-name` names the PR, digits-only check, a stale dispatch or a closed PR is refused, the PR is read through the API). On a dispatch the checkout is the head branch, but the rules and scripts still come from the PR's base sha (`trusted-base`). Differences from a `pull_request` run: the head branch is tested, not the merge result; `repo checks` judges the PR description only for `claude/*` heads; `gitleaks` scans the full history of the branch.

### The wake job: waking the merge bot after the last dispatched check

The 30 minute sweep is a best-effort backstop (GitHub drops scheduled runs). The event-driven wake is `.github/workflows/wake-merge-bot.yml` (`on: workflow_call`, inputs `pr`, `bot_workflow` and the optional `runs_on`). It runs `gh workflow run "$BOT" --ref "$DEFAULT_BRANCH"` **without** `pr`, so the bot does a full sweep of every open `merge:ready` PR (waits are silent, refusals remove the label first). Reason: the bot caller's concurrency group keeps only ONE pending run, so a wake for PR C would cancel a pending wake for PR B and strand B; a sweep covers B as well. `pr` is validated and only used for the log line (`::notice::woke merge bot after checks for PR #N`). The default branch is `github.event.repository.default_branch`. The bot is never dispatched on the head branch: the dispatched checks run the head branch's copy of their files, the bot must not. `pr` must be 1 to 9 digits and `bot_workflow` a plain `name.yml` / `name.yaml` (both through env, never interpolated into the script); a bad input or a failed dispatch prints a `::warning::` and the job still succeeds. The job has `actions: write` and nothing else, no checkout, no secrets.

A caller adds one last job to every workflow in its `check_workflows` that takes `pr`:

```yaml
  wake:
    needs: [<every other job of this workflow>]
    if: ${{ !cancelled() && github.event_name == 'workflow_dispatch' && inputs.pr != '' }}
    permissions:
      actions: write
    uses: duroflex/botvaerk/.github/workflows/wake-merge-bot.yml@<merged main SHA>
    with:
      pr: ${{ inputs.pr }}
      bot_workflow: merge-bot.yml      # your merge bot caller: workflow_dispatch; an input pr must be optional (the wake sends none)
      # runs_on: ${{ vars.RUNNER_LABEL || 'ubuntu-latest' }}   # optional, default ubuntu-latest (GitHub-hosted)
```

- **Self-hosted pools:** a caller that runs on its own runners (for example because its GitHub-hosted minutes are used up) passes `runs_on: <runner label or scale set name>`. The value is used only in the job's `runs-on:`, never in a `run:` line. Callers that pass nothing keep `ubuntu-latest`. If the value comes from a variable, use the fallback form `${{ vars.X || 'label' }}`. An empty string does not fall back to the default and the job will not start.

- `!cancelled()` so the bot is also woken when a check failed (it then refuses and comments); a cancelled run is replaced by a newer run that wakes the bot itself. `inputs.pr != ''` skips runs without a PR (the refresh dispatch, `push`, `schedule`, `pull_request`).
- **Pin rule:** pin the reusable workflow by a SHA that is **merged on `main`** of `duroflex/botvaerk` (never a branch name, a tag you can move, or a SHA that only exists on a PR branch). Botvaerk itself uses `uses: ./.github/workflows/wake-merge-bot.yml`.
- **Not a required check.** Leave `wake` (its check name is `wake / wake`) out of the required checks and of `required_checks` of the merge bot. It can only warn, so it cannot block a merge.
- The bot caller must accept a dispatch from the default branch (see `examples/merge-bot/`); Botvaerk's own caller does.
- Branches cut before the wake job landed carry the old check files and are not woken; `main` merged in (sync) fixes that. The sweep still covers them.
- Voresborn adopts this in a follow-up PR after this one is merged (pin = the merge SHA of this PR).

## Trust model

- The gate judges a PR with the config of its **BASE commit** (`.botvaerk/config.json` from a checkout of the base SHA, exported as the engine's `--trusted-root`), never the head, so a PR cannot loosen its own rules. It runs on `pull_request`, not `pull_request_target`, and only reads.
- Scripts come from `duroflex/botvaerk` at `toolkit_ref`, a ref the caller pins (same ref as the workflow itself, like `merge-bot.yml`). A PR to the project cannot change them.
- The merge bot never merges a PR touching `.github/workflows/**`, `.botvaerk/**` or `toolkit/` (the one exception is a *pure sync*, below); those go **directly to `main`** as the owner's PRs (`claude/*` -> `main` is allowed by `base-allowed` only for exactly those paths, via `base_paths`). So the caller workflows and the rules cannot be changed by the bot's own PRs.
- **Pure sync exception.** A `main` -> `batch/*` sync PR carries only commits the owner already merged to `main`, so the bot skips the protected-path refusal for it, and only for it. The bot treats a PR as a pure sync only when ALL of these hold, read from the API at decision time and again right before the merge: the PR is from this repository (not a fork, `head.repo == base.repo`); the head ref is the repo's default branch; the base matches `target_branches` and is neither the default branch, `main` nor `release`; the author is `github-actions[bot]` (login and `type: Bot`); the head sha is a full 40-hex sha that is an ancestor of, or equal to, the default branch tip (`compare <default>...<sha>` is `identical` or `behind` with `ahead_by` 0). The label `merge:ready`, the required checks and the conflict check apply as always. A pure sync is always merged with a **merge commit** (never squash), whatever `merge_methods` says. The merge call carries the evaluated head sha, so a head that moved is rejected by GitHub; if the PR stopped being a pure sync between decision and merge (head moved, author or ancestry changed) the bot refuses instead. Anything else (fork, human author, another head branch, a bot PR from `claude/*`, a head ahead of or diverged from `main`) keeps the old refusal.
- Least privilege: every reusable workflow has `permissions: {}` at the top and grants per job only what it needs (see Permissions). Actions are pinned by commit SHA with the version in a comment.
- In `rc-build.yml` code from the rc commit runs only in the `build` jobs with `contents: read`. The `publish` job holds the write rights and runs only the pinned toolkit; it accepts regular files that match the part's `asset_glob` from the artifact, no links, no other names. A part's result is **not** taken from the artifact (rc code could forge an `outcome` file): the build step fails its job by the command's exit code, and `publish` (with `actions: read`) reads every part job's conclusion from the Actions API (`--run-id`). That conclusion wins over any file; the file can only make a result worse, and `skipped` counts only for a part that declares `if_exists`. The build matrix as a whole (`needs.build.result`) must also be `success`. A part that said success but left its promised files out is graded FAIL, and a part with no result is FAIL, never a quiet skip.
- Fail closed everywhere: an unreadable issue, an API error, a missing config on the base, a bad date or branch name is a failure, never a pass.

## Permissions

| Workflow | Job rights | Why |
|---|---|---|
| `rc-merge-gate.yml` | `contents`, `pull-requests`, `issues`: read | PR, comments, sub-issues |
| `rc-cut.yml` | `contents: write`, `pull-requests: write`, `issues: write`, `actions: write` | create the rc branch; open and label PRs; read sub-issues, comment; dispatch and read runs |
| `rc-sync-batches.yml` | same four | delete branches; open PRs; conflict issues; dispatch |
| `rc-build.yml` | `plan`, `build`: `contents: read`; `publish`: `contents: write`, `pull-requests: write`, `actions: read` | pre-release and tag; rc -> main PR; read the part jobs' conclusions |
| `merge-bot.yml` | `contents: write`, `pull-requests: write`, `issues: write`, `actions: write` | merge; label and comment on PRs; close the issues a merged PR names (`Closes #N`) and comment on them (the issues API: `issues: write`, `pull-requests: write` does not cover plain issues, a missing right is a 403 that the bot only logs as a warning); dispatch and read runs |
| router (below) | `actions: write` | dispatch the rc workflow |
| `wake-merge-bot.yml` | `actions: write`, nothing else | dispatch the merge bot caller (`workflow_dispatch`, no input, a full sweep) on the default branch |

A reusable workflow cannot get more than its caller grants, so the **calling job** must list these rights.
Repository setting needed: Settings -> Actions -> General -> "Allow GitHub Actions to create and approve pull requests".
The labels `merge:ready` and `rc` are created by GitHub on first use if missing.

## Inputs

`toolkit_ref` is required everywhere: the commit SHA of `duroflex/botvaerk` that holds `toolkit/botvaerk_rc/`.

- **`rc-merge-gate.yml`**: `pr` (digits; `inputs.pr || github.event.pull_request.number`), `toolkit_ref`, `drop_config_keys` (space separated top-level keys to remove from the exported config; only needed for engines older than #124, which reject unknown keys; default none), `require_qa` (default `true`).
- **`rc-cut.yml`**: `toolkit_ref`, `date` (default today UTC), `only` (space separated batch branches), `dry_run`, `check_workflows`, `pr_input_workflows`, `label` (default `merge:ready`).
- **`rc-sync-batches.yml`**: `toolkit_ref`, `sha` (the `main` commit; `inputs.sha || github.sha`), `check_workflows`, `pr_input_workflows`, `label`.
- **`rc-build.yml`**: `toolkit_ref`, `ref` (empty = the branch the caller ran on), `parts`, `extra_results`, `attribution_login` (GitHub login for the `claude-projects-attribution` comment in the rc PR body; empty = none), `pr_label` (default `rc`).

### Parts (the pluggable build)

`rc-build.yml` knows nothing about your stack. You hand it a JSON list of **parts**, each one command:

```json
[{"name": "tests", "label": "Unit tests", "required": true, "command": "make test"},
 {"name": "apk", "label": "Android debug APK", "command": "cd android && ./gradlew assembleDebug && cp app/build/outputs/apk/debug/*.apk \"$RC_OUT\"",
  "if_exists": "android/gradlew", "asset_glob": "*.apk"}]
```

- `name` `[a-z0-9_-]`, `label`, `required` (default false), `command` (required; bash; run in the repo root of the rc commit; `RC_OUT` is the folder for files to attach, `RC_SHA` the commit; the command comes through env, never into a script).
- `if_exists`: path that must exist, else the part is **SKIPPED: no <path> in this commit** (an optional part that is not there yet; never shown as a pass).
- `asset_glob`: files the part must leave in `RC_OUT` (attached to the pre-release). Success without them is FAIL.
- A required part that is not `success` makes the rc RED: the pre-release and the PR are still published, marked "RED, do not merge", and the run ends red.
- Checks the caller runs as its own jobs (for example a reusable PR-check workflow) go in `extra_results` as `name=outcome` lines (`${{ format('checks={0}', needs.checks.result) }}`); they are always required. Note they may have run on a newer commit than the build pinned; keep the rc branch quiet while it builds (the router's concurrency group does).

## Caller example (child repo)

Pin `toolkit_ref` and the `uses:` ref to the same commit SHA of `duroflex/botvaerk` (below `<sha>`). Bump both together.

```yaml
# .github/workflows/merge-gate.yml   (required check name for the bot: "gate / merge-gate")
name: merge gate
run-name: merge gate #${{ inputs.pr || github.event.pull_request.number }}
on:
  pull_request:
    types: [opened, reopened, synchronize, labeled]
    branches: [main, "batch/**", "rc/**"]
  workflow_dispatch:
    inputs:
      pr: {description: "PR number (digits)", type: string, required: true}
concurrency:
  group: ${{ github.workflow }}-${{ github.event.pull_request.number || inputs.pr }}
  cancel-in-progress: true
permissions: {}
jobs:
  gate:
    permissions: {contents: read, pull-requests: read, issues: read}
    uses: duroflex/botvaerk/.github/workflows/rc-merge-gate.yml@<sha>
    with:
      pr: ${{ inputs.pr || github.event.pull_request.number }}
      toolkit_ref: <sha>
```

```yaml
# .github/workflows/cut-rc.yml
name: cut rc
on:
  workflow_dispatch:
    inputs:
      date: {type: string, default: ""}
      only: {type: string, default: ""}
      dry_run: {type: boolean, default: false}
concurrency: {group: cut-rc, cancel-in-progress: false}
permissions: {}
jobs:
  cut:
    permissions: {contents: write, pull-requests: write, issues: write, actions: write}
    uses: duroflex/botvaerk/.github/workflows/rc-cut.yml@<sha>
    with:
      toolkit_ref: <sha>
      date: ${{ inputs.date }}
      only: ${{ inputs.only }}
      dry_run: ${{ inputs.dry_run }}
      check_workflows: "pr-checks.yml security.yml merge-gate.yml"   # each needs workflow_dispatch
      pr_input_workflows: "merge-gate.yml"
```

`sync-batches.yml` is the same shape: `on: push: branches: [main]` plus a `workflow_dispatch` with a `sha` input, calling `rc-sync-batches.yml` with `sha: ${{ inputs.sha || github.sha }}`. The `rc` caller is a `workflow_dispatch` workflow with an optional `ref` input calling `rc-build.yml` (job permissions `contents: write`, `pull-requests: write`, `actions: read`) with your `parts`.

The merge bot caller (see `examples/merge-bot/merge-bot-caller.yml`) lists the gate and your checks:

```yaml
    with:
      toolkit_ref: <sha>
      target_branches: |
        batch/*
        rc/*
      required_checks: |
        checks
        gate / merge-gate          # a job in a reusable workflow is reported as "<caller job id> / <called job name>"
      accept_dispatch_runs: true
      merge_methods: '[{"base":"batch/*","head":"main","method":"merge"}]'   # sync PRs need a merge commit
      post_merge_workflow: post-merge.yml
```

### The post-merge router

The merge bot supports **one** `post_merge_workflow` and dispatches it on the base branch after a merge (a token merge triggers nothing itself). One small workflow routes by branch:

```yaml
# .github/workflows/post-merge.yml
name: post merge
on:
  workflow_dispatch:
    inputs:
      target: {description: "batch/<issue>-<topic> or rc/<date> (empty = the dispatched branch)", type: string, default: ""}
concurrency: {group: "post-merge-${{ inputs.target || github.ref_name }}", cancel-in-progress: false}
permissions: {}
jobs:
  route:
    runs-on: ubuntu-latest
    permissions: {contents: read, actions: write}
    steps:
      - env:
          GH_TOKEN: ${{ github.token }}
          GH_REPO: ${{ github.repository }}
          TARGET: ${{ inputs.target || github.ref_name }}
        run: |
          batch_re='^batch/[0-9]+-[A-Za-z0-9._-]+$'
          rc_re='^rc/([0-9]{4}-[0-9]{2}-[0-9]{2})$'
          if [[ "$TARGET" =~ $batch_re ]]; then
            echo "batch: run your PR checks here, or nothing"
          elif [[ "$TARGET" =~ $rc_re ]] && [ "$(date -u -d "${BASH_REMATCH[1]}" +%F 2>/dev/null)" = "${BASH_REMATCH[1]}" ]; then
            gh workflow run rc.yml --ref "$TARGET" -f ref="$TARGET"
          else
            echo "::error::'$TARGET' is neither batch/<issue>-<topic> nor rc/<real date>"; exit 1
          fi
```

For a batch the router can instead call your reusable PR-check workflow on the batch head (`uses: ./.github/workflows/checks.yml` with `ref: ${{ needs.route.outputs.target }}`). Botvaerk's own router (`botvaerk-post-merge.yml`) is the working copy.

## How a child repo adopts it

1. **Rules on `main` first** (this is the bootstrap, see below): add `.botvaerk/config.json` with `build.base-allowed` rules, merged to `main` by the owner:
   ```json
   {"owner": "<login>", "params": {"build.base-allowed": {"allowed_bases": [
     {"head": "claude/*", "bases": ["batch/*", "main"],
      "base_paths": {"main": [".github/workflows/*", ".github/actions/*", ".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS", ".botvaerk/*", "toolkit/*"]},
      "else_hint": "target a batch/* branch"},
     {"head": "batch/*", "bases": ["rc/*"]},
     {"head": "main", "bases": ["batch/*"], "author": "github-actions[bot]"},
     {"head": "rc/*", "bases": ["main"]},
     {"head": "dependabot/*", "bases": ["main"], "author": "dependabot[bot]"}]}}}
   ```
   The `base_paths` list is the set of paths the merge bot refuses to merge itself: a `claude/*` PR may go straight to `main` only when it changes one of them (the owner reviews and merges it), every other PR must target a batch. The `main` -> `batch/*` rule (author `github-actions[bot]`) lets the sync PRs through. Engines since #124 ignore unknown top-level keys of the config, so project-only keys need no handling; `drop_config_keys` is only for engines older than #124 (their strict loader rejects unknown keys).
2. Add the caller workflows (gate, merge bot, cut rc, sync batches, post-merge, rc) pinned to one botvaerk SHA. Every workflow in `check_workflows` needs `workflow_dispatch` (and, if it judges one PR, `run-name` with the PR number).
3. Set required status checks on the **batch** branches and `rc/*` (a ruleset on `batch/**` and `rc/**`): your checks plus `gate / merge-gate`. Do not require checks on `main` that the `rc -> main` PR can never get: it is opened with the Actions token, so no `pull_request` run starts on it (see Known gaps); the pre-release report is its evidence. Require them on `main` only if you dispatch them on the rc branch yourself.
4. Settings: allow squash and merge commits (sync PRs), delete head branches on merge, allow Actions to create pull requests.
5. Start a batch: one outcome issue = one `batch/<issue>-<topic>` branch from fresh `main` with a first commit. Agents target the batch. Add `merge:ready` to ask the bot to merge. Cut an RC with the cut workflow (or `python3 -m botvaerk_rc.cut_rc --dry-run` locally with a `gh` login) when sub-issues are closed.

## Bootstrap: the first PR is red by design

The gate reads its rules from the **base** branch. The PR that adds the flow to a repo cannot be judged by rules that are
not on `main` yet, so on that PR:

- `gate / merge-gate` is **red** (or never runs): the base commit has no `.botvaerk/config.json` (the export step fails closed with "must exist on the BASE commit") and no `rc-merge-gate.yml` / `toolkit/botvaerk_rc` at `toolkit_ref: main`. Do not waive or loosen this. The owner merges the bootstrap PR through the platform (admin merge or by waiving the required check once), because the bot never merges a PR that touches workflows or `.botvaerk/` anyway.
- Once `.botvaerk/config.json` is on `main`, `build.base-allowed` also fails every `claude/* -> main` PR (rule 1 allows `main` only for PRs that change a protected path). That is the point of the flow. Existing open PRs targeting `main` that touch no protected path must be retargeted to a batch branch (or merged first).
- After the merge, everything is judged by the rules on `main`. Later changes to the rules are PRs to `main` by the owner, judged by the old rules (`build.rule-change-notice` lists them).

## Known gaps in Botvaerk's own adoption

Botvaerk calls its own reusable workflows by relative path (`uses: ./.github/workflows/rc-*.yml`, `toolkit_ref: main`; no pins
to keep in step). Follow-ups left over from the bootstrap PR:

- Since #99 `repo-checks.yml` also runs `build.base-allowed` with the base commit as trusted root (same as the gate), so the bootstrap PR cannot be judged by its own rules there either.
- The `batch` branch of the router runs nothing after a merge (the PR checks ran before it).

## Publishing: draft first, immutable releases (rc_publish)

Repositories with immutable releases refuse every upload to a release once it is published (HTTP 422 "Cannot upload assets to an immutable release"), and a published immutable release and its tag can never change. So `rc_publish` works in this order and publishes **last**:

1. Look the release up in the **list of releases** (`GET /releases`), not `releases/tags/<tag>`: that endpoint hides drafts, so a draft left by an earlier run would be missed and created twice.
2. Create it, or PATCH the existing one, as a **draft** (`draft: true`, `prerelease: true`). A draft has no tag yet; publishing creates it from `target_commitish`. A re-run moves the tag of a published, not immutable release as before.
3. Upload the report and every asset (`gh release upload --clobber`).
4. Open or refresh the `rc/<date> -> main` PR (it links `releases/tag/<tag>`, which exists once published).
5. PATCH `draft: false` (the only call after the uploads). If an upload failed, the release stays an unpublished draft, the run is red and says so; the next run finds the draft in the list and reuses it.

If `rc-<date>` is already **published and immutable** (the rc branch was built again the same day), the tag `rc-<date>.2` is used, then `.3`, and so on: the first one that is a draft, missing or explicitly not immutable. A published release whose answer has no `immutable` field counts as immutable, and so does a tag that exists without any release (left by a deleted release; such a tag can never be used again). If the `rc -> main` PR cannot be opened or refreshed, the release is NOT published (it stays a draft and the run is red); a re-run retries. `rc-build.yml` runs one build per rc ref at a time (concurrency group `botvaerk-rc-build-<repo>-<ref>`, no cancelling); a caller's own group needs a different name. The PR and the report name the tag in use.

## Merge bot: issues and cancelled runs

- A PR that merges into `batch/*` does not close its issues (GitHub closes them only on the default branch). After the bot merges a `claude/*` PR into a `batch/*` branch it closes every open issue the PR body names with `Closes`, `Fixes` or `Resolves #N` (and the other GitHub forms), with a comment linking the PR. Pull requests, closed issues, the PR itself and other repositories (`owner/repo#N`) are left alone; a failure to close is a warning, never a failed merge.
- A required run that was **cancelled** while a newer run of the same workflow exists on the same commit is a wait, not a refusal: GitHub cancelled it because the newer run took over. The merge gate's concurrency group now includes `github.event_name`, so a `pull_request` run and a `workflow_dispatch` run for the same PR no longer cancel each other.

## Known gaps in the flow itself

- The `rc/<date> -> main` PR is opened by `rc_publish` with the Actions token, so it gets no `pull_request` checks, and unlike the batch PRs (which `cut_rc` and the refresh dispatch `check_workflows` on) nothing dispatches them for it: the `publish` job deliberately holds only `contents: write`, `pull-requests: write` and `actions: read`, never `actions: write`, so that the job that publishes cannot start arbitrary workflows. The evidence for the owner is the pre-release report (every part's result, read from the Actions API). A follow-up can add an opt-in `check_workflows` input to `rc-build.yml` (needs `actions: write` on publish).

## Limits

- GITHUB_TOKEN merges and PRs trigger no workflows, so the bot dispatches (see above). The dispatched file must exist on the head branch: a batch cut before the flow landed must first get `main` merged in (`sync_batches` does this on the next rc).
- Every agent usually posts as one GitHub login, so the QA gate proves a `### QA report` comment exists and names another model than `Built by:`, not who wrote it. It is a stopgap for the engine check `validate.qa-report`; switch it off with `require_qa: false` when you have a better gate.
- The `rc -> main` PR is opened with the Actions token, so no `pull_request` checks run on it; the pre-release report is its evidence.
- Jobs of a reusable workflow are named `<caller job id> / <called job name>` in the check list; the merge bot matches that exact string.
- The flow assumes the default branch is `main` and the names `batch/<issue>-<topic>` and `rc/<yyyy-mm-dd>`.

## Test it

```
python3 -m unittest discover -s toolkit/tests -t toolkit      # includes test_rc_*.py, no network
PYTHONPATH=toolkit python3 -m botvaerk_rc.cut_rc --dry-run     # needs gh and GH_REPO
```
