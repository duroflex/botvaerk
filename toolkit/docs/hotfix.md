# Hotfix (reusable workflow)

`.github/workflows/reusable-hotfix.yml` cherry-picks merged PRs from `main` onto the live release, checks them and lands them. Rules: `toolkit/botvaerk_release/hotfix.py`; the jobs: `toolkit/botvaerk_release/hotfix_ci.py`.

## What your repository needs

- `main`, a `release` branch (the live pointer) and release branches `releases/<YYYY-MM-DD>` or `releases/<YYYY-MM-DD>-<n>`. The target is the newest `releases/*` branch whose tip is the commit `release` points at.
- PRs that land on `main` as one first-parent commit (a merge commit or a squash).
- Heavy workflows with `on: workflow_dispatch`. A workflow that declares a boolean input `heavy` (or the name in `heavy_input`) gets it set to `true`.
- A ruleset that lets `GITHUB_TOKEN` fast-forward `releases/*` and `release` and create and delete `hotfix/*`.

## Caller

`.github/workflows/release-hotfix.yml` in your repository. Pin the workflow and `toolkit_ref` to the same commit SHA: the jobs call commands that an older `toolkit_ref` does not have.

```yaml
name: "Release: Hotfix"

on:
  pull_request:
    types: [closed]
    branches: [main]
  workflow_dispatch:
    inputs:
      prs:
        description: "Merged PRs to hotfix, in pick order, separated by spaces (e.g. 985 993)"
        type: string
        required: true

permissions: {}

jobs:
  hotfix:
    permissions:
      contents: write
      pull-requests: write
      actions: write
    uses: duroflex/botvaerk/.github/workflows/reusable-hotfix.yml@<commit sha>
    with:
      prs: ${{ inputs.prs || format('{0}', github.event.pull_request.number) }}
      toolkit_ref: <commit sha>
      heavy_workflows: pr-checks.yml security.yml
```

Optional inputs: `runs_on` (default `ubuntu-latest`), `python_version` (`3.13`), `label` (`hotfix`), `heavy_input` (`heavy`, empty = never set). Do not give the caller a `concurrency` group named `hotfix-...`: the reusable workflow has its own.

## Use

- One fix: put the label `hotfix` on the PR before it merges, or run the workflow on `main` with its number.
- Fixes that depend on each other: run it on `main` with all of them, the one depended on first: `985 993`. At most 10. The heavy checks run once, on `hotfix/985-993` (`hotfix/<n>` for one PR).

## What stops a run

Nothing is pushed or moved, and every listed PR gets a comment that says why:

- a PR in the list is not merged into `main`;
- a cherry-pick conflicts or fails (usually a wrong order or a missing PR); nothing is resolved.

A PR the release already holds is skipped. Red heavy checks land nothing and keep the hotfix branch (delete it before a re-try). `releases/<date>` and then `release` move by fast-forward only; a ref that moved meanwhile holds the run.

## Limit

A fix that changes `.github/workflows/**` cannot be pushed with `GITHUB_TOKEN`: the run fails at the push, and the owner picks it by hand.
