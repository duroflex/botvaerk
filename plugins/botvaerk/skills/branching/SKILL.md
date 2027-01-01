---
name: branching
description: "Branch strategy for agents and humans. Use when creating a branch, naming one, opening or updating a PR, working with parallel agents or worktrees, or when a git command was blocked by the git guard."
---

# Branch strategy

Read `.botvaerk/profile.md` first; it overrides defaults here (who merges, protected branches, prefix).

Trunk-based with short-lived branches. `main` is always releasable; `release` is moved only by the release batch workflow (`deploy` skill).

```
fresh main ──▶ claude/<type>-<issue>-<topic> ──PR (checks green)──▶ main ──batch──▶ release
```

## Who lands a PR on main
- **Without a merge bot (default):** the merger in the profile squash-merges.
- **With the merge bot in trunk mode** (inputs `base: main`, `trunk: true` of the reusable `reusable-next-bot.yml`; the name is historical): the agent asks with the label `merge:ready`. The bot checks that the PR is ready (checks and independent QA green on the head), merges it onto a temporary `main-test/<numbers>` branch, runs the checks there and fast-forwards `main` to the exact commit they ran on. There is no integration branch, release PR or freeze for a release PR.
- **Red `main`:** the bot re-runs the failed checks once, then reverts the last landing. The reverted PR is labelled `next:reverted` (the default `revert_label`): fix it on a new branch from fresh `main`, open a new PR and ask again. While `main` is red or still being checked, the queue waits.
- **Protected paths** (workflows, actions, CODEOWNERS, `.botvaerk/`, `toolkit/` and `protected_paths` in `.botvaerk/config.json`): the bot refuses these PRs and the merger merges them by hand, unless the project opted in to `land_protected` (deep-tier QA PASS plus its extra required checks).
- **QA is bound to the head.** The QA report names the PR's head on a `Reviewed head:` line. A later push needs a new QA; only a clean base merge that adds nothing to the PR's own files beyond the base's own changes keeps it.

Setup and details: `toolkit/docs/trunk-flow.md` in the Botværk repository.

## Rules
1. **One task = one branch = one PR.** Start from the latest remote `main` and create the branch from it.
2. **Names:** `claude/<type>-<issue>-<topic>`, lowercase, naming the GitHub issue the work closes, e.g. `claude/feat-57-split-parser`. No issue (small chores): `claude/<type>-<topic>`. Types: `feat`, `fix`, `chore`, `docs`, `eval`, `sec`. Never keep a tool-assigned name; push to a proper name before opening the PR. Dependabot keeps `dependabot/...`.
3. **Short-lived:** hours, not days. Before opening or updating a PR, bring it up to date with the latest remote `main` by rebasing (or merging, if the branch is shared).
4. **Small:** over about 400 changed lines (excluding generated files), split it.
5. **Never** push to `main` or `release`, never plain `--force` (only `--force-with-lease` on your own branch), never merge a PR; the platform (branch protection) and the merge bot are the real guard, the hook only catches the forms it can see. **Only the merger in the profile, or the project's merge bot, puts a PR on `main`**; the merger uses **squash**.
6. **Parallel agents** each use their own git worktree, in a sibling folder named `<repo>-<topic>` on its own `claude/<type>-<topic>` branch made from the latest remote `main`, never two agents in one folder. Point each git command at that worktree's folder; the hook reads the branch of that worktree. Remove the worktree after merge.
7. **Mergeable before "ready".** Before calling a PR ready, read GitHub's mergeable state and the list of other open PRs' files: no conflicts with the latest `main`, no overlap. Resolve or coordinate first; never report it ready with conflicts.
8. **Avoid shared append-points across parallel PRs.** Files that many PRs edit in the same place (changelog, shared workflow, index, list or table) cause conflicts. Give each PR its own file instead: a changelog fragment, a new workflow file for a new CI check, one file per item; generate indexes rather than editing them by hand. When planning several PRs at once, first list the files each will touch and look for overlap; split, reorder or merge the overlapping work before starting.
9. **No stacked PRs.** Stacked feature PRs (`claude/*` onto `claude/*`) stay banned: the parent's squash merge rewrites history, so the child conflicts. If the work is too big to wait, split it so each part stands alone. PRs target `main`; the project's `allowed_bases` (config param of `build.base-allowed`, which enforces it) may name other bases. Agents never merge a PR themselves: they ask the merge bot with `merge:ready`, where the project has one.
10. **A PR that adds or changes a check says which open PRs it affects** (list them in the PR body). When a base branch moves, the reusable `refresh-open-prs` workflow is the backstop: it comments on every open PR on it (label `needs:base-merge`, once per base commit) so the **owner merges the base into its own branch** (a merge commit), and the owner's push runs the checks. **Bots never push to PR branches**: a github-actions[bot] commit starts `pull_request` runs that wait for a person to approve them (GitHub, 2026-05-21), which blocks the required checks. Agents never wait for the owner to press "Update branch".
11. **Ready means ready.** A PR is marked ready for review only when it is green, has no conflicts and has passed independent QA (a separate thread on a different model, for real changes; a change the check measures as trivial, at most 10 lines in 1 file and no protected path, may carry `QA: self-check (trivial)` instead); every other PR stays a draft. Nobody but its owner sees a red or conflicting PR in the review queue. `refresh-open-prs` converts a PR to draft with a reason comment when it conflicts or a workflow run goes red (and, where `qa_gates` is set, when it lacks a QA PASS), and the engine check `build.ready-means-ready` says the same per PR. When woken by a draft flip or the label `needs:base-merge`, the owning agent merges the base into its branch (a merge commit), fixes the problem, waits for green, removes the label and marks the PR ready again. It never asks the owner about conflicts.
12. **One PR per coherent change.** One PR holds the files that must change together to make one change work, and no more; two open PRs never edit the same file (the WARN check `build.no-file-overlap` lists the overlap). When files overlap, sequence the work or merge the changes into one PR before opening the second; never stack PRs. A related follow-up that can stand alone is its own PR.
13. **After merge** the branch is deleted. Follow-up work is a new branch from fresh `main`.

## Areas: who works where
Parallel agents (rule 6) stay out of each other's way when each owns one area of the repo.
- CODEOWNERS maps every path to its owner; `# area:` headers group rules into areas; an area marked `(shared)` holds files any change may touch.
- One agent owns an area at a time. Before the first edit, an agent in its own worktree claims its area (`python3 -m botvaerk_checks areas claim <area>`); the guard and `build.area-claim` keep it inside, `build.pr-area` keeps the PR inside.
- A lead splits work by area and starts one owner agent per area, in parallel. Work that needs a file in another area is handed to that area's owner agent as its own PR, never edited across the border. `Area override: <reason>` in the PR body is for the rare change that truly cannot be split.
- Areas are drawn from evidence: `areas fit` shows how many past changes stay in one area; redraw the areas when the fit drops.

## Pre-PR self-check (default)
The PR is one instance of the `self-check` skill. Before pushing or opening or updating a PR, where the repo has them, run the engine's local checks (`python3 -m botvaerk_checks run --event local --context local`, which includes `build.pr-closes`, `build.pr-evidence`, `build.pr-replaces`, `build.changelog-fragment` and `build.versions`) and then the **Pull request** checklist in `self-check` `references/checklists.md` for the judgement items. It does not replace the Reviewer, QA or CI; the CI check and the guard hook remain the enforcement.

## Who owns what
- **Flow manager owns the policy.** It is an explicit Kanban policy. A change to it goes through a Botværk PR.
- **DevSecOps owns enforcement:** the guard hook, the CI check, and the platform rulesets. It keeps them working.
- **Developer runs the pre-PR self-check;** the Flow manager owns the Pull request checklist.
- **Reviewer checks every PR:** name, one issue, `Closes #N`, size.
- **Merger** only merges green PRs.

## How it's enforced
| Where | What | Applies to |
|---|---|---|
| Platform rulesets on the default branch (if the plan allows) | PR required, check "branch policy" green, no force push or deletion, squash only | everyone, any tool |
| Reusable CI check `pr-branch-policy.yml` | branch name, issue number for `feat`/`fix`, `Closes #N` in the PR body matching the branch | every PR |
| Botværk repo CI `pr-checks.yml` (this repo only) | script tests, plugin folder free of scripts and command blocks, plugin version equals CHANGELOG, every engine check runs or is listed as not fitting, no dead paths in docs | every PR to Botværk |
| Botværk repo CI `pr-changelog-fragments.yml` (this repo only) | fragment names and content, a fragment for the branch issue, no `CHANGELOG.md` edit outside a release branch | every PR to Botværk |
| Optional plugin `botvaerk-guard` (hook) | refuses commits on protected branches, pushes to them, file edits outside the area claimed in the worktree, plain `--force`, wrong branch names (same rule as the CI check), `gh pr merge`, the API and `curl`/`wget` merge forms the hook can see, and pushes to branches matching a `protected_branches` glob; reads the branch of the worktree the command runs in | every Claude Code session with that plugin |
| Botværk toolkit check `build.base-allowed` (CI, `pr-own-checks.yml`) | PR base allowed for its head (`allowed_bases`, config from the trusted root); `claude/*` never onto `claude/*` | every PR |
| Toolkit check `build.area-claim` (local run, also before a push through the hook) | the change stays in the claimed area plus shared areas | worktrees with a claim |
| Toolkit checks `build.codeowners-complete` and `build.pr-area` (CI, where the project wires them) | every changed file has an owner; the PR stays in one area or says `Area override:` | every PR |
| Pre-PR self-check | throw-away Small-model subagent checks name, `Closes #N`, attribution, title, size, the changelog fragment, shared-file overlap, secret file names before the push | every PR by an agent; advisory, not enforcement |
| Reviewer | checks name, one issue, `Closes #N`, size on every PR | every PR |
| Merge bot (where the project has one) | lands `merge:ready` PRs whose checks and QA are green, tested on `main-test/<numbers>` first; reverts a landing that turns `main` red | PRs it may land |
| Merger | merges only green PRs, always squash | PRs the bot does not land |

The hook is optional and lives in the separate `botvaerk-guard` plugin; the Botværk README explains how to add it. It reads optional `.botvaerk/config.json` (`protected_branches` (entries may be globs such as `next-*`), `branch_prefix`, `allowed_types`, `require_issue_types`; see `templates/config.json`). Without it the rules above still apply as instructions, backed by the CI check and rulesets. If the platform can't enforce rulesets, the owner merging only green PRs is the real guard.

## Set up the CI check and ruleset
The owner adds the branch policy check to the project's CI and, where the plan allows, a one-time ruleset that requires it. The setup steps are in `docs/branch-policy-setup.md` in the Botværk repository. The status check is named "branch policy"; Dependabot branches pass.

## New-repo setup checklist
When a repo is created or adopted, check once (and list what the owner must do):
- The default branch is the intended one (usually `main`) and is the one the rules and CI target.
- Delete head branches automatically on merge; squash merging (plus what the merge bot needs, see below).
- Rulesets on `main` and `release` where the plan allows; else say plainly that the owner merging only green PRs is the guard.
- The branch policy check is added and required; the `stage:` labels exist.

## One-time platform settings (owner)
- PR settings: allow squash merging; also allow merge commits if the standalone merge bot (`reusable-merge-bot.yml`) uses a `merge` rule (GitHub answers 405 otherwise); delete head branches automatically.
- Rule for `main`: require a PR, require the status checks, require up-to-date branches, block force pushes, no bypass.
- With the merge bot in trunk mode, the bot updates `main` directly, so a rule that requires a PR blocks it: make a GitHub App the bot pushes with a bypass actor of that rule, and only that App (`toolkit/docs/trunk-flow.md`, "Push with a GitHub App token").
- With the merge bot in trunk mode, set `merge_gate.qa_bases` to `["main"]` in `.botvaerk/config.json`, or the merge gate does not require QA for PRs into `main`.
- Rule for `release`: only the release workflow may push; block force pushes.
