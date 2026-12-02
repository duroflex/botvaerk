---
name: branching
description: "Branch strategy for agents and humans. Use when creating a branch, naming one, opening or updating a PR, working with parallel agents or worktrees, or when a git command was blocked by the git guard."
---

# Branch strategy

Read `.botvaerk/profile.md` first; it overrides defaults here (who merges, protected branches, prefix).

Trunk-based with short-lived branches. `main` is always releasable; `release` is moved only by the release batch workflow (`deploy` skill).

```
fresh main ──▶ claude/<type>-<issue>-<topic> ──PR (checks green)──▶ merger squash-merges ──▶ main ──batch──▶ release
```

## Rules
1. **One task = one branch = one PR.** Start from the latest remote `main` and create the branch from it.
2. **Names:** `claude/<type>-<issue>-<topic>`, lowercase, naming the GitHub issue the work closes, e.g. `claude/feat-57-split-parser`. No issue (small chores): `claude/<type>-<topic>`. Types: `feat`, `fix`, `chore`, `docs`, `eval`, `sec`. Never keep a tool-assigned name; push to a proper name before opening the PR. Dependabot keeps `dependabot/...`.
3. **Short-lived:** hours, not days. Before opening or updating a PR, bring it up to date with the latest remote `main` by rebasing (or merging, if the branch is shared).
4. **Small:** over about 400 changed lines (excluding generated files), split it.
5. **Never** push to `main` or `release`, never plain `--force` (only `--force-with-lease` on your own branch), never merge a PR. **Only the merger in the profile merges**, always with **squash**.
6. **Parallel agents** each use their own git worktree, in a sibling folder named `<repo>-<topic>` on its own `claude/<type>-<topic>` branch made from the latest remote `main`, never two agents in one folder. Point each git command at that worktree's folder; the hook reads the branch of that worktree. Remove the worktree after merge.
7. **After merge** the branch is deleted. Follow-up work is a new branch from fresh `main`.

## Pre-PR self-check (default)
Before pushing or opening or updating a PR, the agent spawns a throw-away subagent on the smallest model (Haiku; the profile may name another). It gets only the branch name, the PR title, the PR body and `git diff --stat`, plus this checklist:
- (a) The branch matches `claude/<type>-<issue>-<topic>` and the type is in `allowed_types` (default `feat`, `fix`, `chore`, `docs`, `eval`, `sec`; `test` is not allowed).
- (b) A `feat` or `fix` branch names an issue, and the PR body has `Closes #N` with the same N.
- (c) The PR body starts with the attribution lines the profile or session requires.
- (d) The title is conventional, `<type>: ...`, with an allowed type.
- (e) Size is under about 400 changed lines.
- (f) Where the repo uses them, the version bump and the CHANGELOG entry are present.
- (g) No secret or personal-data patterns in the file names of the diff stat (`.env`, keys, dumps).

The subagent is read-only: no edits, no tool use beyond reading. It returns `PASS` or a list of findings, one line each. The agent fixes the findings and re-runs the check once before pushing; if it still fails, the agent reports instead of pushing.

This is cheap and mechanical. It does not replace the Reviewer, QA or CI; the CI check and the guard hook remain the enforcement.

## Who owns what
- **Flow manager owns the policy.** It is an explicit Kanban policy. A change to it goes through a Botværk PR.
- **DevSecOps owns enforcement:** the guard hook, the CI check, and the platform rulesets. It keeps them working.
- **Developer runs the pre-PR self-check;** the Flow manager owns its checklist.
- **Reviewer checks every PR:** name, one issue, `Closes #N`, size.
- **Merger** only merges green PRs.

## How it's enforced
| Where | What | Applies to |
|---|---|---|
| Platform rulesets on the default branch (if the plan allows) | PR required, check "branch policy" green, no force push or deletion, squash only | everyone, any tool |
| Reusable CI check `branch-policy.yml` | branch name, issue number for `feat`/`fix`, `Closes #N` in the PR body matching the branch | every PR |
| Optional plugin `botvaerk-guard` (hook) | refuses commits on protected branches, pushes to them, plain `--force`, wrong branch names (same rule as the CI check), `gh pr merge`; reads the branch of the worktree the command runs in | every Claude Code session with that plugin |
| Pre-PR self-check | throw-away Small-model subagent checks name, `Closes #N`, attribution, title, size, version and CHANGELOG, secret file names before the push | every PR by an agent; advisory, not enforcement |
| Reviewer | checks name, one issue, `Closes #N`, size on every PR | every PR |
| Merger | merges only green PRs, always squash | every PR |

The hook is optional and lives in the separate `botvaerk-guard` plugin; the Botværk README explains how to add it. It reads optional `.botvaerk/config.json` (`protected_branches`, `branch_prefix`, `allowed_types`, `require_issue_types`; see `templates/config.json`). Without it the rules above still apply as instructions, backed by the CI check and rulesets. If the platform can't enforce rulesets, the owner merging only green PRs is the real guard.

## Set up the CI check and ruleset
The owner adds the branch policy check to the project's CI and, where the plan allows, a one-time ruleset that requires it. The setup steps are in `docs/branch-policy-setup.md` in the Botværk repository. The status check is named "branch policy"; Dependabot branches pass.

## One-time platform settings (owner)
- PR settings: allow only squash merging; delete head branches automatically.
- Rule for `main`: require a PR, require the status checks, require up-to-date branches, block force pushes, no bypass.
- Rule for `release`: only the release workflow may push; block force pushes.
