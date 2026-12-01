---
name: branching
description: Branch strategy for agents and humans. Use when creating a branch, naming one, opening or updating a PR, working with parallel agents or worktrees, or when a git command was blocked by the git guard.
---

# Branch strategy

Read `.botvaerk/profile.md` first; it overrides defaults here (who merges, protected branches, prefix).

Trunk-based with short-lived branches. `main` is always releasable; `release` is moved only by the release batch workflow (`deploy` skill).

```
fresh main ──▶ claude/<type>-<issue>-<topic> ──PR (checks green)──▶ merger squash-merges ──▶ main ──batch──▶ release
```

## Rules
1. **One task = one branch = one PR.** Start from a fresh `main`:
   `git fetch origin main && git switch -c claude/<type>-<topic> origin/main`
2. **Names:** `claude/<type>-<issue>-<topic>`, lowercase, naming the GitHub issue the work closes, e.g. `claude/feat-57-split-parser`. No issue (small chores): `claude/<type>-<topic>`. Types: `feat`, `fix`, `chore`, `docs`, `eval`, `sec`. Never keep a tool-assigned name; push to a proper name before opening the PR. Dependabot keeps `dependabot/...`.
3. **Short-lived:** hours, not days. Before opening or updating a PR: `git fetch origin main && git rebase origin/main` (or merge, if the branch is shared).
4. **Small:** over about 400 changed lines (excluding generated files), split it.
5. **Never** push to `main` or `release`, never plain `--force` (only `--force-with-lease` on your own branch), never merge a PR. **Only the merger in the profile merges**, always with **squash**.
6. **Parallel agents** each use their own git worktree (`git worktree add ../<repo>-<topic> -b claude/<type>-<topic> origin/main`), never two agents in one folder. Run git there with `git -C <dir> ...` or `cd <dir> && git ...`; the hook reads the branch of that worktree. Remove it after merge: `git worktree remove ../<repo>-<topic>`.
7. **After merge** the branch is deleted. Follow-up work is a new branch from fresh `main`.

## Who owns what
- **Flow manager owns the policy.** It is an explicit Kanban policy. A change to it goes through a Botværk PR.
- **DevSecOps owns enforcement:** the guard hook, the CI check, and the platform rulesets. It keeps them working.
- **Reviewer checks every PR:** name, one issue, `Closes #N`, size.
- **Merger** only merges green PRs.

## How it's enforced
| Where | What | Applies to |
|---|---|---|
| Platform rulesets on the default branch (if the plan allows) | PR required, check "branch policy" green, no force push or deletion, squash only | everyone, any tool |
| Reusable CI check `branch-policy.yml` | branch name, issue number for `feat`/`fix`, `Closes #N` in the PR body matching the branch | every PR |
| Optional plugin `botvaerk-guard` (hook) | refuses commits on protected branches, pushes to them, plain `--force`, wrong branch names (same rule as the CI check), `gh pr merge`; reads the branch of the worktree the command runs in | every Claude Code session with that plugin |
| Reviewer | checks name, one issue, `Closes #N`, size on every PR | every PR |
| Merger | merges only green PRs, always squash | every PR |

The hook is optional: install `botvaerk-guard` (`/plugin marketplace add duroflex/botvaerk`, then `/plugin install botvaerk-guard@botvaerk`). It reads optional `.botvaerk/config.json` (`protected_branches`, `branch_prefix`, `allowed_types`, `require_issue_types`; see `templates/config.json`). Without it the rules above still apply as instructions, backed by the CI check and rulesets. If the platform can't enforce rulesets, the owner merging only green PRs is the real guard.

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
    # optional: with: { prefix: "claude/", types: "feat,fix,chore,docs,eval,sec", require_issue_types: "feat,fix" }
```
The status check is named "branch policy" (the job name; some setups show it as "branch-policy / branch policy"; copy the exact name from a PR before you set the ruleset). Dependabot branches pass. The logic is in `.github/scripts/branch_policy.sh`; run its tests with `bash .github/scripts/test_branch_policy.sh`.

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

## One-time platform settings (owner)
- Pull Requests: allow only squash merging; delete head branches automatically.
- Rule for `main`: require a PR, require the status checks, require up-to-date branches, block force pushes, no bypass.
- Rule for `release`: only the release workflow may push; block force pushes.
