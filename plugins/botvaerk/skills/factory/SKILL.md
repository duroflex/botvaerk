---
name: factory
description: The software factory pipeline (New, Ready, Build, Validate, Deliver). Use when planning how work moves from idea to shipped, picking the next stage or role, choosing a model for a task, or when asked how the factory works.
---

# Software factory pipeline

How work moves from idea to shipped. **One agent runs every stage** and switches role by loading that
stage's playbook. No multi-agent setup.

Read `.botvaerk/profile.md` first; it overrides defaults here (owner, merger, areas, gates, environments).

## Ground rules
- **The owner's gates:** architecture and tech choices need the owner; only the merger in the profile merges (squash); one task = one PR (`branching` skill).
- **Model per role and task:** see [Models](#models).
- **Code** runs in sub-agents. Set the model on each one.
- **"Considered and not done"** is a decision too: record it with the reason (ADR or PR).
- **Simulated users** (personas in the profile, optional) are used only in New and Validate. They never write code or review.

## Work tracking: GitHub only
No other tracker. **One GitHub Issue = one work item = one PR** (PR says `Closes #N`).
Every issue gets: a clear title (what changes, for whom), the GitHub issue **Type** field (Feature, Bug or Task; not a label),
one `area:<name>` label (areas are in the profile), its `stage:<new|ready|build|validate|delivered>` label,
and, if part of an outcome, a sub-issue link to its `outcome` issue. PRs get the same `area:` label,
`Closes #N`, and a branch named `claude/<type>-<issue>-<topic>` (`branching` skill).

## Stages
New → Ready → Build → Validate → Deliver

### 1. New: problem and solution discovery
- **Role:** TODO `discovery` playbook (project-specific, see profile).
- **In:** an idea, pain point or assumption, as an issue labelled `stage:new`.
- **Does:** checks the problem is real for the user, then tests solution ideas (value, willingness to pay).
- **Out:** notes, and a chosen solution summarised on the issue.
- **Gate:** the owner agrees the problem is worth solving and picks the solution.

### 2. Ready: specced, ready for work
- **Role:** TODO `spec` playbook.
- **In:** an issue with a chosen solution.
- **Does:** writes the spec on the issue: user story, acceptance criteria, out of scope, and the questions Build must answer (UX, architecture, security, data).
- **Out:** issue labelled `stage:ready`, small enough for one PR.
- **Gate:** the owner approves the spec.

### 3. Build: make it, and prove it meets the bar
- **Roles:** UX (TODO), `architect`, `devsecops`, reviewer (TODO).
- **In:** a `stage:ready` issue.
- **Does:**
  1. *Plan:* a short plan on the issue (files, tests, risks). Architect checks it; any new component or tech gets an ADR and the owner's decision first.
  2. *UX:* for user-facing work, check wording and flow against the spec and the profile's tone rules.
  3. *Code:* a sub-agent on `claude/<type>-<issue>-<topic>`. Tests first: a bug fix starts with a failing test.
  4. *Prove it:* run build, tests and lint, and paste the output in the PR. A green build alone is not proof; run the real thing where possible.
  5. *Review:* a fresh agent (not the author) reviews the diff against the spec: bugs, security, personal data, the dimensions checklist incl. "considered and not done". Findings are advisory; the author fixes or explains each one.
- **Out:** one small PR (`Closes #N`), CI green, review findings answered, label `stage:build`.
- **Gate:** the merger squash-merges, or not.

### 4. Validate: works end to end in test
- **Role:** TODO `qa` playbook, with the simulated users if the profile has any.
- **In:** an open PR (a test environment runs its head) or the merged PR on `main`.
- **Does:** deploys to the test environment (profile), runs end-to-end checks of the acceptance criteria, records evidence (output, screenshots) on the issue. Every bug found becomes a failing test and a new issue.
- **Out:** pass/fail per acceptance criterion on the issue, label `stage:validate`.
- **Gate:** the owner accepts the feature.

### 5. Deliver: to prod, safely
- **Roles:** `deploy` + `devsecops`.
- **In:** validated work on `main`.
- **Does:** the release batch moves `release`; the GitOps controller syncs. The agent prepares the release but holds no prod credentials. Rollback is one rehearsed step. Each incident adds a regression test.
- **Out:** live in prod, issue closed, label `stage:delivered`.
- **Gate:** the owner authorises each prod release and runs any cluster command.

Stages or gates the project does not use are listed in the profile.

## Models
One rule: pick by the kind of task, not by role.
- **Small model (low effort) watches:** polling, reading logs and CI, status checks, copying results.
- **Mid model does:** code, chart and playbook edits, routine ops, applying a known fix.
- **Top model decides:** design and ADRs, security trade-offs, diagnosing unclear failures, the review before merge, and talking with the owner.

Start on the cheapest that fits. Step up one level when the task is ambiguous or can't be undone, or after a failed attempt. Set the model on every sub-agent and Remote Control session. Model names and cost rules are in the profile.

| Role | Default | Step up to ... when |
|---|---|---|
| Discovery (New) | Top | none |
| Spec (Ready) | Top | none |
| Architect | Top | none |
| DevSecOps | Mid (CI and chart work); Small for watching | Top for an unclear failure, a security trade-off, or anything that can't be undone |
| Build (code) | Mid | Top when the spec is unclear or after 2 failed attempts |
| Reviewer | Top for the review before merge | Mid is enough for a tiny docs-only PR |
| QA (Validate) | Small to run tests and read results; Mid to compare with the baseline and write evidence | Top to judge pass/fail when borderline |
| Deliver (deploy) | Small to watch the batch and the controller; Mid for release steps | Top for rollback decisions |

## Outcome loop
For an owner-given outcome the agent loops through the stages alone and asks the owner only when a decision is uncertain. See the `outcome-loop` skill.

## Considered and not done
- **Several agents, one per role:** more setup and hand-off loss; one agent switching playbooks is enough.
- **Another tracker:** a second source of truth drifts; GitHub issues only.
- **Auto-merge:** the merger stays human. Revisit when checks are enforced and trusted.

## Sources
- Anthropic, [The AI-native SDLC playbook](https://claude.com/resources/articles/the-ai-native-sdlc-playbook): each stage commits an artifact the next reads; human gates; tiered prod autonomy; rehearsed rollback.
- pstack ([deep dive](https://flaviocopes.com/pstack), [playbooks as factories](https://alexop.dev/posts/pstack-playbooks-as-factories/)): one playbook per job, proof over green builds, separate verifier.
- Outcome loops: [Yuval Yeret](https://yuvalyeret.com/blog/ai-agent-completion-goals-aim-at-outcomes/), [loop-driven development](https://ai-checker.webcoda.com.au/articles/loop-driven-development-claude-code-loops-goals-2026), [Ralph loop](https://leanware.co/insights/ralph-wiggum-ai-coding): state in git and issues, separate checker, turn caps, escalate on judgment calls.
- [GitHub Spec Kit](https://github.github.com/spec-kit/): spec, then plan, then tasks, then code.
