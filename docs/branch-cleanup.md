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
| `merged` | `false` | Also delete branches whose latest same-repo PR was merged, but only while the branch tip is still that PR's head commit. |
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

The names and a summary line go to the job log and the job summary.
