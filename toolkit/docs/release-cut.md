# Release cut (reusable workflow)

`.github/workflows/reusable-release-cut.yml` releases one commit of `main`. Rules: `toolkit/botvaerk_release/cut.py`.

It creates `releases/<YYYY-MM-DD>` (`-2`, `-3`, ... on the same day, UTC) at the commit the run started on, and fast-forwards `release` to it, in one atomic push. The first cut creates `release`. Nothing is merged, forced or deleted.

## Use

In this repository: Actions, "Release: Cut", Run workflow on `main`. Tick `dry_run` to see what would happen without changing anything.

## What stops a cut

Nothing moves, and the run summary says why:

- a required check is red on the commit, or has not finished (or never ran) within `wait_minutes`. The newest run of each name counts;
- `release` is not an ancestor of the commit, because it holds commits that `main` does not have (such as a [hotfix](hotfix.md) cherry-pick). The cut does not merge them; the owner decides;
- the push is refused (a ruleset, or `release` moved meanwhile). `GITHUB_TOKEN` has no `workflows` right: if GitHub refuses the push for that reason, the owner pushes the commit by hand: `git push --atomic origin <sha>:refs/heads/releases/<date> <sha>:refs/heads/release`.

A commit that `release` already holds ends the run green with nothing to do.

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

`.github/workflows/release-cut.yml`. Pin the workflow and `toolkit_ref` to the same commit SHA, and name only checks that run on `main`.

```yaml
name: "Release: Cut"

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

Optional inputs: `wait_minutes` (20, at most 25), `runs_on` (`ubuntu-latest`), `python_version` (`3.13`).
