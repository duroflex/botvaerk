# Changelog

## Unreleased
- `devsecops/references/security-review.md` (new) plus pointers in `devsecops` and `reviewer`: a defensive security-review checklist by area and a finding format (severity, where, evidence, fix, proof required). Ideas learned from two MIT-licensed public skills: affaan-m/ecc `security-review` at commit 4adeee6732a12d1540f49a4d50a38ce8c97f9a53 and cloudflare/security-audit-skill at commit c1c8a8c1471069fb0e188eeaff69b8e8db6564a8. Nothing is vendored or copied; only defensive review ideas were taken, offensive and hunting content deliberately left out.
- Scripts and hooks audit (#42): `docs/scripts-audit.md` lists which playbook steps are deterministic. New `scripts/` (stdlib python3, with tests): `check_plugin_dir.py` (no scripts, hooks, shebangs, build files or command code blocks in `plugins/botvaerk`), `check_pr_body.py` (`Closes #N` against the branch, verification block present), `check_versions.py` (`plugin.json` against the newest CHANGELOG heading). New workflow `.github/workflows/repo-checks.yml` runs them on every PR. `branching`, `reviewer` and `self-check` now say "run the script" instead of describing the manual check. README notes how to keep CLAUDE.md slim.
- New rule (owner): Botværk never pins a concrete version, tag, SHA or digest in what projects inherit; it says the project pins an exact version. `devsecops` states it; the Gitleaks example in `docs/secret-hygiene.md` is a placeholder.
- `setup` gains a secret-hygiene step: recommends gitignore entries (`settings.local.json`, `CLAUDE.local.md`, `.env`, secret-bearing `.mcp.json`, kubeconfigs, `*.pem`) and a pre-commit Gitleaks hook, lists gaps and offers to apply. Copy-paste snippets live in the new `docs/secret-hygiene.md` (outside the plugin folder). `devsecops` gains a secret-hygiene default.
- New `guardrails` skill: six layers every AI feature walks item by item (input guards, tool gate, limits, output guards, human approval, evals and monitoring), each marked done or considered-and-not-done with a reason; zero trust on user input and LLM output; a guardrail record template. Wired into `architect`, `spec`, `reviewer`, `compliance`, `self-check`, `devsecops` and `factory`.
- `architect` dimensions: tenant isolation is mandatory for multi-user systems (user ID from the token only, every query scoped, row-level security as backstop, non-guessable IDs, cross-user authorization tests); single-user systems record why not. `qa`, `testing`, `devsecops` and `spec` carry the matching checks. Defensive only.
- `testing`: mutation and property tests as a Build gate (threshold from the profile or owner, never invented); an invariant hunt step (list implicit invariants, encode each as a property test or assertion, a counterexample is a bug, formal proofs only for small critical pieces); both added to the Reviewer checks and Exit checks.
- `testing`, `qa`: platform to e2e tool table (Playwright for web and PWA; Maestro, Appium, XCUITest and Espresso for native mobile; iOS needs macOS runners); no single default, the profile picks.

## 0.11.1
- Rule 9 refined (owner): only unrequested reports and docs are banned; any step with a deterministic expected result is a script, and a script the owner has agreed to may be added by the agent (`factory`, `self-check` PR checklist).

## 0.11.0
- New **Learn** mechanism in `factory`: every escaped bug and every owner correction becomes a rule, script or blocking hook in the step where it happened, plus a regression test for bugs; context-agnostic rules go to Botværk, project-specific ones stay in the project repo. Principles added: generalise a correction as broadly as it logically extends; do what was asked, no unrequested reports or docs; any step with a deterministic expected result is a script, not agent reasoning.
- `factory` Models: hand decide-work that turns into do-work to a new session on the lower tier.
- `spec`, `testing`: an owner-set threshold or target is used exactly; any change goes back to the owner.
- `branching`: mergeable before "ready" (no conflicts with `main` or open PRs); new-repo setup checklist (default branch, auto-delete branches, rulesets). `setup` command checks the platform settings.
- `devsecops`: pin-and-mirror third-party artifacts with the owner's OK; automation tokens get the narrowest scope and never ask for root-equivalent rights; events over polling.
- `reviewer` and `self-check`: announce any new CI check, scan or gate; evidence block, mergeable and owner-number checks on the PR checklist; owner messages say the exact action and give a plain verdict against the target.
- `discovery`: read pasted or external input in project context; ask what it is for when unsure.

## 0.10.0
- New `self-check` skill: before any handoff or outward step (PR, issue or gate comment, spec or acceptance criteria, decision card, ADR, deploy or release, new third-party artifact or network change, message to the owner), the agent spawns a throw-away subagent on the small-tier model (mid tier for spec and acceptance criteria; the profile maps tiers to concrete models). It gets only the artifact and a checklist for that kind of output, is read-only, and returns PASS or one-line findings. The agent fixes them and re-runs once, else reports instead of proceeding. Cheap, mechanical, advisory; a PASS is not proof, and it does not replace the Reviewer, QA, CI, the guard hook, the gates or the owner. One checklist per output kind in `references/checklists.md`; the profile's standing rules are added. The pre-PR check in `branching` is now the Pull request checklist of this skill. `factory` gains the principle "Self-check every handoff", a generic Build step, and a Models row; `gate.md` says the gate comment passes it before posting.

## 0.9.1
- Auto-continue: a passed gate no longer ends the run. `factory` gains an "Auto-continue" section: after a gate passes (and the owner's yes where the profile names an owner gate) the same run starts the next stage, and stops only for owner gates still waiting for a yes, real decisions (architecture/ADR, low confidence, repeated failures), irreversible or outward-facing steps, and the merge. `gate.md`, `discovery`, `spec` and `outcome-loop` say the same: ask once at an owner gate, then carry on.

## 0.9.0
- New `testing` skill: unit, integration and e2e levels; who owns each (Developer unit and integration, tests first; Spec test plan names the level per criterion; Reviewer checks tests would fail if the code were wrong; QA owns e2e and reuses Build scripts; DevSecOps owns the CI job per level; Operate adds a regression test per incident).
- New rule: QA runs in a separate agent or thread from the developer, on a different model where the project has more than one (`qa`, `factory` Validate, `testing`).
- `factory` Ready and Build exit checklists reference the testing skill; `templates/profile.md` gains "Test jobs in CI"; the Spec template's test plan names the level.
- New rule (owner): every acceptance criterion must be measurable by a program (automated test, or metric with threshold and pass/fail) and provable empirically (evidence from a real run: pasted output, metric value, log; never assertion or code reading), else it fails Definition of Ready. `spec`, `factory`, `reviewer`, `qa`, `testing` and the Spec template updated; QA sends non-measurable criteria back to Ready, and the reviewer and QA reject claims without run evidence.

## 0.8.1
- `sandbox` skill: what to do when a push waits behind a failing sync (Argo retries the original commit until retries end or Terminate); low retry limit recommended for the sandbox work app (example updated), guard-rails app keeps its longer retry. Read-only cluster checks use custom-columns, not jsonpath with inner quotes.

## 0.8.0
- New stage is stricter (`discovery` skill): look in the repo, profile and ADRs before asking; attack the premise (build at all, reframe, hidden scope, non-code fix, narrowest version) with a verdict; interview the owner one question at a time, each with a recommended answer from the repo, until problem, non-goals, success signal and shift-left points are closed; compare 2 or 3 real approaches plus do nothing.
- The Discovery brief is now the **Problem & Premise Brief**: premise findings, non-goals, success signal, shift-left flags, approaches and recommendation, interview decisions. It stands alone so Ready can start in a fresh context. `spec`, `ux` and `compliance` use the new name; `spec` sends a brief back if it would need to ask.
- `factory`: New stage roles, exit checklist and gate updated; new ground rule "look before you ask"; gstack office hours added to sources. `gate.md`: owner gates quote the owner's yes; New → Ready checks the brief stands alone.

## 0.7.0
- New command `/botvaerk:setup` (`quick` or `full`): reads the repo, interviews the owner and writes `.botvaerk/profile.md` (and `.botvaerk/config.json` when branch rules differ). No shell commands in the command body.
- README: audience is near-enterprise-grade building, not prototypes; the name explained; quick start uses the setup command; new "Why it works this way" section.

## 0.6.5
- Listing polish: plugin.json gains homepage, repository, documentation, support and privacy links and keywords, and a plain-language description. README opens with what Botværk is for, who it's for, what it needs and a quick start; install command fixed; the CI check is no longer listed under the guard plugin. New `PRIVACY.md` (no data collected).

## 0.6.4
- Plugin directory: `branching` skill avoids the words fetch, install and pull next to commands (download-and-run lint still matched).

## 0.6.3
- Plugin directory: `branching` skill states the worktree steps and the CI check setup in words (no git one-liners, no link to the remote workflow) to clear the download-and-run warning.

## 0.6.2
- Plugin directory fix: the CI check and ruleset setup (remote reusable workflow, `gh api` heredoc, test script command) moved from the `branching` skill to `docs/branch-policy-setup.md` at the repo root; the skill links to it.

## 0.6.1
- Plugin directory fixes: sandbox Kubernetes templates moved out of the plugin to `examples/sandbox/` (the Helm `Chart.yaml` and the ApplicationSet token reference were refused inside a plugin); the skill and profile link to them. Branching skill states git steps in words and points to the README for installing `botvaerk-guard`. Skill descriptions are quoted YAML.

## 0.6.0
- Branch policy has named owners (`branching` skill): the Flow manager owns the policy (an explicit Kanban policy; changes go through a Botværk PR), DevSecOps owns enforcement (guard hook, CI check, platform rulesets), the Reviewer checks every PR (name, one issue, `Closes #N`, size). One line each in the `factory`, `flow`, `devsecops` and `reviewer` skills.
- New reusable workflow `.github/workflows/branch-policy.yml` (`workflow_call` with `prefix`, `types`, `require_issue_types`), with the logic in `.github/scripts/branch_policy.sh` and a test, `.github/scripts/test_branch_policy.sh`. It checks the branch name, that `feat` and `fix` name an issue, and that the PR body has `Closes #N` for the same issue.
- `branching` skill: how to call the check (pinned by commit SHA) and the one-time `gh api` ruleset command for owners. The "How it's enforced" table is updated.
- `templates/config.json` gains `require_issue_types`.
- `botvaerk-guard` 0.2.0: the branch name check is the same rule as the CI check (type list from config, issue number required for `require_issue_types`, default `feat,fix`; topic is lowercase letters, digits and single dashes).


## 0.5.0
- Sandbox skill reworked: a sandbox lives as long as its PR and is torn down only when the work is finished (merged, closed or unlabelled), never because a run failed.
- Nothing depends on a workstation being online: creation, updates, teardown and safety nets run in the hosting cluster.
- GitOps PR generator (Argo CD ApplicationSet `pullRequest` as the reference): two Applications per labelled PR from two ApplicationSets. Guard rails (project `sandbox-guardrails`) come from the release branch; the PR content (project `sandbox`) is workloads only, so a PR can neither create namespaces nor loosen guard rails.
- Safety nets: the generator as source of truth, alerts for sandbox count and orphans, idle sandbox PRs listed in the flow review.
- Defaults: max 2 open sandboxes, quota 2 CPU, 4 GiB memory, 10 GiB storage. An end-to-end self-test PR is described.
- Templates replaced: removed `rbac.yaml`, `admission-policy.yaml`, `reaper-cronjob.yaml`, `namespace.yaml`; added `applicationset.yaml`, `appproject.yaml`, `guardrails/` (Helm chart) and `alerts.yaml`.
- Environments skill and profile template: sandbox lifetime is "its PR"; the Sandboxes profile section has new fields. Flow skill: idle sandbox PRs in the flow review.

## 0.4.0
- Directory-ready: `botvaerk` now has no hooks and only Markdown, JSON, YAML and PNG files, plus a plugin icon (`.claude-plugin/icon.png`).
- The git guard hook moved to the new companion plugin `botvaerk-guard` (0.1.0) in the same marketplace. Install: `/plugin marketplace add duroflex/botvaerk`, then `/plugin install botvaerk-guard@botvaerk`. It still reads `.botvaerk/config.json`, so existing projects keep working.
- `branching` skill: enforcement by hook is optional; without it the rules apply as instructions plus GitHub branch protection.
- Sandbox YAML templates: comments moved onto their own lines (no behaviour change).

## 0.3.0
- Six stages: Operate added after Deliver. DevSecOps owns it (SRE hat): SLOs and error budgets, incidents, blameless postmortems, access reviews, patching, backup checks. Incidents and recurring toil feed New with `source:operate` issues.
- Factory: roles per stage, exit checklists, hand-over artifacts on the issue, gate comments (PASS, CONCERNS, FAIL, WAIVED), WIP limits, new labels (`stage:deliver`, `stage:operate`, `source:operate`), principles (one agent many hats, shift-left, Lean with Kanban, left to right only, owner gates). `stage:delivered` is replaced by `stage:deliver`.
- Factory references: `gate.md` and `artifacts.md`.
- New skills: discovery, spec, ux, compliance, flow, reviewer, qa.
- Deploy ends with a Release note and Ops hand-over; outcome-loop respects gates and WIP limits; architect also works in Ready.
- Profile template: Operate gate, WIP limits, Compliance regimes, project skill slots for the new roles.
- New `environments` skill: tiers (local, sandbox, test, staging, prod) with stability targets, data rules, parity, promotion by image digest and alerting.
- Profile template: environments table gains "Stability target" and "Data" columns and a "not yet" line.
- New `sandbox` skill: throw-away namespaces with caps, an expiry, a reaper and a "prove clean" proof on the issue. Templates in `templates/sandbox/` (RBAC, ValidatingAdmissionPolicy, namespace guard rails, reaper CronJob).
- Profile template: optional "Sandboxes" section.

## 0.2.1
- DevSecOps: "Read-only checks without a prompt", a pinned read-only wrapper as the one allow-listed door for ops checks.

## 0.2.0
- DevSecOps lists operator steps after a merge, in the PR and the reply, and follows up until the owner confirms each one.
- Profile template: optional "Operator steps" trigger table.
- Deploy skill points to it.

## 0.1.0
- Initial Botværk (`botvaerk`) plugin, extracted from voresborn.
- Skills: factory, outcome-loop, architect, devsecops, deploy, branching.
- Hook: git guard with optional `.botvaerk/config.json`.
- Templates: project profile and hook config.
- Licence: Apache 2.0 (LICENSE, NOTICE).
