# Housekeeping

Reusable workflow `.github/workflows/reusable-housekeeping.yml` keeps the Actions tab and the backlog of YOUR repo tidy. It is a dry run until you say otherwise. Pin the toolkit by full commit SHA.

```yaml
name: housekeeping

on:
  schedule:
    - cron: "17 3 * * *"
  workflow_dispatch:
    inputs:
      dry_run:
        type: boolean
        default: true

permissions: {}

jobs:
  housekeeping:
    permissions:
      actions: write
      issues: write
      pull-requests: read
      contents: read
    uses: duroflex/botvaerk/.github/workflows/reusable-housekeeping.yml@<botvaerk-commit-sha> # pin to a full commit SHA
    with:
      dry_run: ${{ github.event_name != 'schedule' && inputs.dry_run }}
```

## Inputs

| Input | Default | Meaning |
|---|---|---|
| `dry_run` | `true` | Print `would delete ...` and send no writes. Set `false` to delete. |
| `retention_days` | `30` | Logs and artifacts of runs older than this (and at most 30 days further back, see Expiry) are deleted. Below 7 or above 3650 the run fails (exit 2). |
| `stale_days` | `7` | `stage:` issues and draft PRs with no update for this long are flagged. 1 to 3650. |
| `runs_on` | `ubuntu-latest` | Runner label. |

## What it does

1. **Parked runs.** A run with conclusion `action_required` (waiting for approval) is deleted (the run record) when its head repository is YOUR repo and its head commit is the head commit of an open PR opened by `github-actions[bot]` on that branch, or when it is older than 1 day, belongs to this repo, all its linked PRs are closed and its head commit is not the head of any open PR (a run on a commit that a closed and an open PR share is kept). A run from a fork is never touched, even when its branch has the same name as a bot PR branch, and neither is a run of another commit. No other run is touched. A failed look-up of one PR is logged and the other runs go on.
2. **Expiry.** Logs and artifacts of completed runs are deleted for runs created in a moving window: between `retention_days` + 30 days ago and `retention_days` ago, except for a run whose head commit is the head of an open PR. The run records stay. Runs older than the window are not looked at (GitHub itself expires logs after 90 days), so a backlog older than that is not cleaned up. GitHub lists runs newest first and returns at most 1000 per query, so in a window with more runs than that the oldest ones are not reached; they are left to GitHub's own 90-day expiry. The runs that were listed are handled oldest first. Each day the window moves one day on; logs that are already gone count as a call, not as a deletion. Artifacts whose own `expires_at` is more than 31 days after their creation were kept long on purpose and stay.
3. **Flagging.** Open issues with a `stage:` label and open draft PRs with no update for `stale_days` are listed in ONE open issue "Housekeeping: stale items" (label `cleanup`). Its body is rewritten on every run, and the issue is closed with a comment when the list is empty. Nothing is ever closed or deleted for you.

Each deletion is one log line: `deleted run <id> (<why>)`, `deleted logs of run <id> (...)`, `deleted artifacts <n> of run <id>`. A dry run prints `would delete ...` instead. The last line is `# summary: ...`, also written to the job summary.

## Design note: parked runs of bot PRs

A parked run on an open bot PR is deleted at once, whatever its age. That removes the "Approve and run" button for it. This is intended: the sync PRs get their checks dispatched by the next bot instead of by approving the parked run.

## Limits

- At most 300 deletions (runs, logs and artifacts, one each) and 600 API calls (deletions, 404/410 answers and PR look-ups; list calls are not counted) per run; the summary says when a cap stopped the run. Nothing carries over except that the window moves on the next day, so what the cap left is only reached while it is still inside the window.
- One second between write calls.
- The first rate-limit answer (429, or 403 with `Retry-After`, `X-RateLimit-Remaining: 0` or "secondary rate limit" in the text) stops all deletions, is printed, and fails the job (exit 1).
- Without the list of open PRs nothing is deleted.
- An error on one item is logged and the rest go on; any API error fails the job at the end. Logs or artifacts that are already gone (404/410) are not errors.
- GitHub lists runs newest first and at most 1000 per query: in a window with more completed runs than that the oldest are not seen and fall back to GitHub's 90-day expiry.
