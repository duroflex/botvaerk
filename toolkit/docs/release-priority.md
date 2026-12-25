# Releases go first (reusable workflow)

GitHub Actions has no job priority, and self-hosted runner pools are shared, so many PR checks can starve a release run.
`.github/workflows/reusable-release-priority.yml` cancels the PR check runs when the release starts and runs them again
when it is done. No runner is reserved. Rules: `toolkit/botvaerk_release/priority.py`.

## What is cancelled

A run is cancelled only when all of this holds:

- its event is `pull_request` (also `pull_request_target` if `events` lists it) and it is queued, in progress, waiting,
  requested or pending;
- an open PR has exactly its head commit, so it can be run again;
- it is not the release run itself, not on the default branch and not on a branch starting with `test_branch_prefix`
  (default `<default branch>-test/`);
- its workflow file is not in `protected_workflows` (default `merge-bot.yml`, `next-bot.yml`, `merge-request.yml`,
  `merge-refresh-prs.yml`; your own list replaces it) and it calls no merge bot reusable workflow;
- none of its PRs has the `repair_label` (default `next:unblock`).

`push`, `schedule`, `workflow_dispatch` and `workflow_run` runs are never cancelled.

## What runs again

`mode: cancel` returns the cancelled runs as the output `cancelled` (also in the run summary). `mode: resume` runs exactly
those again when the PR is still open at the same head, the run really ended as cancelled, nobody ran it again and no newer
run of the workflow exists on that commit. It waits up to 10 minutes for runs that are still ending. A run it cannot start
again makes the job red and is named in the log: run it again by hand.

## The merge bot

A cancelled check does not cost a PR its `merge:ready` label and does not make it a draft. The merge bot treats a run
cancelled less than 180 minutes ago as not finished: what already succeeded in it counts, everything else is a wait. It
cannot tell who cancelled, so this also holds for a run a person cancelled or a job that hit its timeout; after 180 minutes
that is refused as before. Re-pin the merge bot (`reusable-next-bot.yml` and its `toolkit_ref`) to a version with this rule
before you use release priority, else it refuses the PRs whose checks were cancelled.

## Caller

Three jobs around the release job. Pin the workflow and `toolkit_ref` to the same commit SHA.

```yaml
jobs:
  priority:
    permissions:
      actions: write
      contents: read
      pull-requests: read
    uses: duroflex/botvaerk/.github/workflows/reusable-release-priority.yml@<commit sha>
    with:
      mode: cancel
      toolkit_ref: <commit sha>

  release:
    needs: priority
    if: ${{ !cancelled() }}
    # your release job

  resume:
    needs: [priority, release]
    if: ${{ always() }}
    permissions:
      actions: write
      contents: read
      pull-requests: read
    uses: duroflex/botvaerk/.github/workflows/reusable-release-priority.yml@<commit sha>
    with:
      mode: resume
      toolkit_ref: <commit sha>
      cancelled: ${{ needs.priority.outputs.cancelled }}
```

`resume` must need every release job, so the checks start again only when the release is done. Optional inputs: `events`,
`protected_workflows`, `repair_label`, `test_branch_prefix`, `dry_run`, `runs_on` (`ubuntu-latest`).

## Limits

- The `priority` job needs a runner too. Keep `runs_on` on a pool that the PR checks do not use, or it waits behind them.
- PR checks that start after the cancel (a push during the release) are not cancelled.
- A second release that starts while the first one's checks run again cancels and records them itself.
- A cancelled job with `if: always()` still runs while its run ends.
- A run that is run again with `GITHUB_TOKEN` may fire no `workflow_run` when it ends, so the merge bot needs its
  `schedule` or another wake to notice.
