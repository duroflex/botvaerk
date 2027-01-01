# Branch cleanup

Reusable workflow `.github/workflows/reusable-branch-cleanup.yml` deletes branches in YOUR repo. It is a dry run until you say otherwise. Pin the toolkit by full commit SHA.

```yaml
name: branch cleanup

on:
  workflow_dispatch:
    inputs:
      branches:
        description: "Branches to delete (newline or space separated)"
        default: ""
      stale:
        type: boolean
        default: false
      merged:
        type: boolean
        default: false
      dry_run:
        type: boolean
        default: true

permissions: {}

jobs:
  cleanup:
    permissions:
      contents: write
      pull-requests: read
    uses: duroflex/botvaerk/.github/workflows/reusable-branch-cleanup.yml@<botvaerk-commit-sha> # pin to a full commit SHA
    with:
      branches: ${{ inputs.branches }}
      stale: ${{ inputs.stale }}
      merged: ${{ inputs.merged }}
      dry_run: ${{ inputs.dry_run }}
```

## Inputs

| Input | Default | Meaning |
|---|---|---|
| `branches` | empty | Branch names to delete, separated by newlines or spaces. |
| `stale` | `false` | Also delete branches whose latest same-repo PR was closed unmerged. |
| `merged` | `false` | Also delete branches whose latest same-repo PR was merged, but only while the branch tip is still that PR's head commit. Also turns on the two leftover rules and the kept list below. |
| `only` | empty | One branch name. Only that branch is considered, and it must still satisfy the `merged` or `stale` rule (it is not "listed"). Cannot be combined with `branches`. Use it to clean up right after a PR merged. |
| `min_age_hours` | `24` | Minimum age of the tip commit. A value below 24 is allowed only together with `only`, otherwise the run fails. `0` deletes a branch whose PR was just merged. |
| `dry_run` | `true` | Print `would delete <name>  # <reason>` and delete nothing. Set `false` to delete. |
| `runs_on` | `ubuntu-latest` | Runner label. |

## Safety rules

Every branch is re-checked live right before its ref is deleted. A branch that fails a rule is skipped with a reason; a skip is not a failure. Only API errors fail the job.

- Never `main`, `release`, `test`, `next` or the default branch.
- Never the head or base of an open PR.
- Never a branch whose tip commit is newer than `min_age_hours` (24 unless `only` lowers it).
- With `merged`, never a branch that has commits after the merged PR's head commit, so nothing pushed after the merge is lost.
- Plain names only: no wildcards, spaces or `..`.
- `rc/*`, `batch/*` and `dependabot/*` only when listed in `branches` (and still not in an open PR). `stale` and `merged` never pick them: a merged PR into an rc does not prove the rc landed.
- Only the git ref is deleted; nothing else in the repo changes.

## Leftovers (`merged` only)

`merged` also deletes, with all the safety rules above:

- a branch whose tip is already in the default branch (compare `default...tip` is 0 commits ahead). A branch just created from the default branch and not yet committed to counts, once its tip commit is older than `min_age_hours`;
- an untouched `hotfix/<n>`, the hotfix workflow's cherry-pick branch left behind by a run. All of these must hold:
  PR `<n>` was merged into the default branch; the tip is committed by `github-actions[bot]`; its `(cherry picked from
  commit <sha>)` line names a commit in the default branch; and it has exactly one parent, which is contained in `release`.
  Anything else stays, for example a resolved conflict or a commit added by hand, and a repo without a `release` branch
  keeps them all. A branch with commits after its own merged PR is never taken by this rule. `hotfix/<first>-<last>` is not covered.

Neither rule takes the bot's own branches: `releases/*`, `merge-bot/*`, `main-test/*` or `<default>-test/*`.

A sweep (not `only`) also lists, as `kept <name>: <reason>`, the branches older than 7 days that stay and have no open PR. Protected and bot-owned branches are not listed.

The names and a summary line go to the job log and the job summary.
