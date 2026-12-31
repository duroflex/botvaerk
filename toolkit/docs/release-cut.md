# Release cut (reusable workflow)

`.github/workflows/reusable-release-cut.yml` releases one commit of `main`. Rules: `toolkit/botvaerk_release/cut.py`.

It creates `releases/<YYYY-MM-DD>` (`-2`, `-3`, ... on the same day, UTC) from the commit the run started on, and fast-forwards `release` to the same commit, in one atomic push. The first cut creates `release`. Nothing is text-merged, forced or deleted.

## After a hotfix

A [hotfix](hotfix.md) cherry-picks onto `release`, so `release` is then no longer an ancestor of `main`. The cut releases a new commit instead: the tree of the `main` commit, with two parents, the `release` tip and the `main` commit. `release` still fast-forwards, and a later change, revert or delete on `main` wins. Every later cut works the same way.

Because that commit holds only what `main` has, the cut first checks every commit on `release` that is not in the `main` commit and is newer than the last such cut. Each must be a `git cherry-pick -x` of a commit that is in the `main` commit (the line `(cherry picked from commit <sha>)`, which Hotfix writes). A merge commit made by hand does not count. The check proves where a commit came from, not that a hand-resolved pick has the same content.

## Which checks apply

The required checks are read on the `main` commit. A result commit is new and has no check runs of its own; its tree is the same as the checked commit's. A required status check on `release` or `releases/*` would therefore refuse it.

## Use

In this repository: Actions, "Create New Release", Run workflow on `main`. Tick `dry_run` to see what would happen without changing anything.

The run cancels the PR check runs when it starts and runs them again when it ends: [release priority](release-priority.md).

## What stops a cut

Nothing moves, and the run summary says why:

- a required check is red on the commit, or has not finished (or never ran) within `wait_minutes`. The newest run of each name counts;
- `release` holds a commit that the cut would lose (see [After a hotfix](#after-a-hotfix)). Land the change on `main` and run again; a fix that landed after the run started needs a new run. Otherwise the owner decides;
- the push is refused (a ruleset, or `release` moved meanwhile). `GITHUB_TOKEN` has no `workflows` right: if GitHub refuses the push for that reason, the owner runs the script by hand in a fresh full clone, with their own git and `gh` sign-in: `python3 toolkit/botvaerk_release/cut.py --repo OWNER/REPO --cut-sha <sha> --date <YYYY-MM-DD> --required-checks "repo checks, gitleaks"`.

A `main` commit that `release` already holds ends the run green with nothing to do.

## One-time step (owner)

Add a ruleset that blocks deleting `release` and moving it backwards. Run once as a repository admin and replace `OWNER/REPO`:

```bash
gh api -X POST repos/OWNER/REPO/rulesets --input - <<'JSON'
{"name": "Release pointer", "target": "branch", "enforcement": "active",
 "conditions": {"ref_name": {"include": ["refs/heads/release"], "exclude": []}},
 "rules": [{"type": "deletion"}, {"type": "non_fast_forward"}]}
JSON
```

Do not restrict who may push to `release` or `releases/*`: the cut pushes with `GITHUB_TOKEN`.

## Caller in another repository

`.github/workflows/release-cut.yml`. Pin the workflow and `toolkit_ref` to the same commit SHA, and name only checks that run on `main`. A caller that uses the check `build.workflow-names` also needs `"names": {"release-cut.yml": "Create New Release"}` in `.botvaerk/workflow-groups.json`.

```yaml
name: "Create New Release"

on:
  workflow_dispatch:
    inputs:
      dry_run:
        type: boolean
        default: false

permissions: {}

jobs:
  cut:
    permissions:
      contents: write
      checks: read
    uses: duroflex/botvaerk/.github/workflows/reusable-release-cut.yml@<commit sha>
    with:
      toolkit_ref: <commit sha>
      dry_run: ${{ inputs.dry_run }}
      required_checks: repo checks, gitleaks
```

Optional inputs: `wait_minutes` (20, at most 25), `runs_on` (`ubuntu-latest`).

The only action used is `actions/checkout`, so the repository's Actions policy has to allow nothing else. The script runs with the runner's own `python3` (3.12 on `ubuntu-latest`); a self-hosted runner needs `python3`, `git` and `gh`.
