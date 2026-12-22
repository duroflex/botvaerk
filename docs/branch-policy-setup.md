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
      pull-requests: read
      issues: read
    uses: duroflex/botvaerk/.github/workflows/pr-branch-policy.yml@<commit sha>
    # optional: with: { toolkit_ref: "<the same commit sha>", prefix: "claude/", types: "feat,fix,chore,docs,eval,sec", require_issue_types: "feat,fix", runs_on: "ubuntu-latest" }
```
`runs_on` is the runner label for the job (default `ubuntu-latest`, GitHub-hosted); set it to run on your own runner. The same optional `runs_on` input exists on `reusable-merge-bot.yml`, `reusable-wake-merge-bot.yml`, `reusable-toolkit-doctor.yml` and `reusable-refresh-open-prs.yml`.
The status check is named "branch policy" (the job name; some setups show it as "branch-policy / branch policy"; copy the exact name from a PR before you set the ruleset). Dependabot branches pass. The workflow checks out Botværk at `toolkit_ref` (default `main` for now; pass the same commit sha as the workflow pin, making it a required sha is a follow-up) and runs the engine checks `build.branch-name` and `build.pr-closes` (the one copy of the rules, tested in `toolkit/tests/`). `prefix`, `types` and `require_issue_types` become the params of `build.branch-name`; the check reads the PR through the API, so the job needs no checkout of your repository. Heads `main` and `next` of this same repository (the next flow) are not judged.

## Guard config keys (`.botvaerk/config.json`)
Read by the `botvaerk-guard` hook; all optional, defaults in `plugins/botvaerk-guard/hooks/git_guard.py`:
- `protected_branches` (default `["main","release"]`; entries may be globs such as `next-*`), `branch_prefix` (`"claude/"`), `allowed_types`, `require_issue_types` (`["feat","fix"]`): the branch rules.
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
