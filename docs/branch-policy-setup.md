# Branch policy: CI check and ruleset setup

Setup steps for the `branching` skill of the Botværk plugin. Kept outside the plugin folder so the plugin stays plugin-directory clean.

## Use the CI check
Add `.github/workflows/branch-policy.yml` to your project. Pin by commit SHA, not by tag or branch:
```yaml
name: branch policy
on:
  pull_request:
    types: [opened, edited, reopened, synchronize]
permissions: {}
jobs:
  branch-policy:
    permissions:
      contents: read
    uses: duroflex/botvaerk/.github/workflows/branch-policy.yml@<commit sha>
    # optional: with: { prefix: "claude/", types: "feat,fix,chore,docs,eval,sec", require_issue_types: "feat,fix", runs_on: "ubuntu-latest" }
```
`runs_on` is the runner label for the job (default `ubuntu-latest`, GitHub-hosted); set it to run on your own runner. The same optional `runs_on` input exists on `merge-bot.yml`, `wake-merge-bot.yml`, `toolkit-doctor.yml` and `refresh-open-prs.yml`.
The status check is named "branch policy" (the job name; some setups show it as "branch-policy / branch policy"; copy the exact name from a PR before you set the ruleset). Dependabot branches pass. The logic is in `.github/scripts/branch_policy.sh`; run its tests with `bash .github/scripts/test_branch_policy.sh`.

## Guard config keys (`.botvaerk/config.json`)
Read by the `botvaerk-guard` hook; all optional, defaults in `plugins/botvaerk-guard/hooks/git_guard.py`:
- `protected_branches` (default `["main","release"]`; entries may be globs such as `batch/*`, `rc/*`), `branch_prefix` (`"claude/"`), `allowed_types`, `require_issue_types` (`["feat","fix"]`): the branch rules.
- `toolkit_path`: the toolkit directory (the one containing `botvaerk_checks/`), relative to `CLAUDE_PROJECT_DIR`; env `BOTVAERK_TOOLKIT` is the fallback. When set and found, a `git push` or `gh pr create` the branch rules allow also runs `python3 -m botvaerk_checks run --event local --format md` and is blocked (exit 2, findings on stderr) if it exits 1. Fail-open: no toolkit, any other exit code or a 60 s timeout only prints a warning and allows.

## One-time ruleset (owner)
For repos whose plan allows rulesets (public repos on Free do). Run once as a repo admin, after the check has run on one PR so the name exists. Replace `OWNER/REPO`:
```bash
gh api -X POST repos/OWNER/REPO/rulesets --input - <<'JSON'
{
  "name": "branch policy",
  "target": "branch",
  "enforcement": "active",
  "conditions": { "ref_name": { "include": ["~DEFAULT_BRANCH"], "exclude": [] } },
  "rules": [
    { "type": "deletion" },
    { "type": "non_fast_forward" },
    { "type": "pull_request", "parameters": {
        "required_approving_review_count": 0,
        "dismiss_stale_reviews_on_push": false,
        "require_code_owner_review": false,
        "require_last_push_approval": false,
        "required_review_thread_resolution": false,
        "allowed_merge_methods": ["squash"] } },
    { "type": "required_status_checks", "parameters": {
        "strict_required_status_checks_policy": true,
        "required_status_checks": [ { "context": "branch policy" } ] } }
  ]
}
JSON
```
