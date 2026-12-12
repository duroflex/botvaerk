# Housekeeping

Reusable workflow `.github/workflows/housekeeping.yml` keeps the Actions tab and the backlog of YOUR repo tidy. It is a dry run until you say otherwise. Pin the toolkit by full commit SHA.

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
    uses: duroflex/botvaerk/.github/workflows/housekeeping.yml@<botvaerk-commit-sha> # pin to a full commit SHA
    with:
      dry_run: ${{ github.event_name != 'schedule' && inputs.dry_run }}
```

## Inputs

| Input | Default | Meaning |
|---|---|---|
| `dry_run` | `true` | Print `would delete ...` and send no writes. Set `false` to delete. |
| `retention_days` | `30` | Logs and artifacts of runs older than this are deleted. Below 7 the run fails (exit 2). |
| `stale_days` | `7` | `stage:` issues and draft PRs with no update for this long are flagged. |
| `runs_on` | `ubuntu-latest` | Runner label. |

## What it does

1. **Parked runs.** Runs with conclusion `action_required` (waiting for approval) on the head branch of an open PR opened by `github-actions[bot]`, or older than 1 day on a closed PR, are deleted (the run record). No other run is touched.
2. **Expiry.** Logs and artifacts of completed runs older than `retention_days` are deleted, except for a run whose head commit is the head of an open PR. The run records stay.
3. **Flagging.** Open issues with a `stage:` label and open draft PRs with no update for `stale_days` are listed in ONE open issue "Housekeeping: stale items" (label `cleanup`). Its body is rewritten on every run, and the issue is closed with a comment when the list is empty. Nothing is ever closed or deleted for you.

Each deletion is one log line: `deleted run <id> (<why>)`, `deleted logs of run <id> (...)`, `deleted artifacts <n> of run <id>`. A dry run prints `would delete ...` instead. The last line is `# summary: ...`, also written to the job summary.

## Limits

- At most 300 deletions per run (runs, logs and artifacts count one each); the summary says when the cap stopped the run. The next run continues.
- Without the list of open PRs nothing is deleted.
- An error on one item is logged and the rest go on; any API error fails the job at the end. Logs or artifacts that are already gone are not errors.
- GitHub lists at most 1000 runs per query, so a very large backlog is cleared over several runs.
