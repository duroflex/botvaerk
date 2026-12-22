---
name: factory
description: "The software factory pipeline (New, Ready, Build, Validate, Deliver, Operate). Use when planning how work moves from idea to shipped and running, picking the next stage, role or gate, choosing a model for a task, setting WIP limits, or when asked how the factory works."
---

# Software factory pipeline

How work moves from idea to shipped and running. **One agent runs every stage** and switches hat by
loading that stage's playbook. No multi-agent setup.

Read `.botvaerk/profile.md` first; it overrides defaults here (owner, merger, areas, gates, WIP limits, environments).

## Principles
- **One agent, many hats.** A gate is checked by a different hat than the author. The pre-merge review is done by a fresh sub-agent.
- **Shift left.** Security, compliance and privacy, testability, UX and operability questions are raised in New, answered in Ready, checked in Build. Finding one first in Validate or Operate is a process defect: the Flow manager (`flow` skill) logs it and adds the missing check to the earliest stage.
- **Lean with Kanban.** Pull, not push. WIP limits per stage. Explicit policies (the exit checklists). Visible flow with `stage:` labels (a GitHub Project board is optional). Stop the line on FAIL. Measure cycle time. Improve a little, often (kaizen). No sprints.
- **Left to right only, without pausing.** An issue moves to the next `stage:` label only after a PASS gate comment ([gate.md](references/gate.md)). FAIL sends it back to the stage that owns the fix, with the reason. Each hand-over, gate comment and owner question first passes the self-check.
- **Self-check every handoff.** Before any hand-over, gate comment, owner question or outward step, a throw-away small-model subagent checks it against a short checklist and the agent fixes the findings. See the `self-check` skill.
- **Learn from every miss.** Every escaped bug and every time the owner has to correct your approach becomes a rule or hook in the step where it happened, plus a regression test for a bug. See [Learn](#learn-every-miss-becomes-a-rule).
- **Generalise a correction.** Apply an owner's rule as broadly as it logically extends, not only to the case in front of you. Ask yourself where else the same mistake could happen, and fix those places too.
- **Do what was asked, no extras.** Do not produce reports or docs the owner did not ask for; just do the task. A hand-over artifact a skill names is not an extra.
- **Clean and small by default.** Every code-writing role follows [clean-code.md](references/clean-code.md): smallest change, delete what it makes obsolete, refactor what it touches, tests first.
- **Deterministic steps are scripts.** Anything whose expected result is deterministic (a check, a format, a count, a lookup, a repeated command sequence) is a script, not agent reasoning, to save tokens and reduce variance. The agent runs the script and reads its result. Agree a new script with the owner first; once they have agreed, add it yourself.
- **Every role's exit artifact is checked by a script.** Not left to prose. A role with a playbook but nothing checking its artifact is a miss (see Learn): add the script, and a CI check where it can run on a PR. Today these are engine checks (`python3 -m botvaerk_checks list`): `build.pr-evidence`, `build.pr-replaces`, `ready.test-plan` (test plan per criterion), `validate.qa-report` (independent QA report), `build.ci-green`; `gate:waived` set by the owner is the only escape. Per release, `scripts/test_report.py` (per release: tests per level, and per merged PR the plan, evidence and QA verdict; gaps listed).
- **Say who is speaking.** Every message to the owner (chat, threads, gate comments, PR and issue comments) opens with the speaking role's tag; a message that spans roles (status, summaries) uses 🤝 Coordinator. Tags and the role each skill speaks as: [role-tags.md](references/role-tags.md). The profile may override tags.
- **Roles pitch in.** When more than one role has something valuable to add to the owner's prompt, each adds a short input under its own tag, from its own perspective. A role with nothing valuable to add stays silent; no filler turns.
- **Owner gates** (default, the profile can change them): New to Ready (the owner picks the solution), Ready to Build (the owner approves the spec), Build to Validate (the owner merges; where a merge bot in trunk mode lands the PR, the bot's checks and QA are the gate, see the `branching` skill), Deliver (the owner authorises each prod release). Validate to Deliver and Deliver to Operate pass on PASS alone.

## Auto-continue (the owner is in the loop only for real decisions)
A passed gate is not a stopping point. **When an issue moves to the next stage, the same run starts that stage's work straight away** (New → Ready → Build → Validate → ...), with that stage's playbook, until it reaches a real decision. Never end a run, or ask "shall I continue?", just because a gate passed. Do not wait for the next scheduled or manual run either.

Stop only when one of these is true:
- **An owner gate with no yes yet.** Ask once (decision card, or the question on the issue if the owner is away) with a recommendation. When the owner's yes arrives, quote it in the gate comment, move the label and carry on at once in the same run. The yes covers the move and the next stage's routine work; do not ask again.
- **A real decision:** an architecture or tech choice or ADR, a "considered and not done" call, low confidence (ambiguous requirement, legal or personal-data guess), the same check failing 3 times, or two playbooks disagreeing.
- **An irreversible or outward-facing step:** prod, deletes, spending money, messages or posts outside the project.
- **The merge.** Only the merger in the profile merges, or the project's merge bot (label `merge:ready`, see the `branching` skill). If the merger must merge, say so after the PR is ready and go on to what does not need the merge (for example Validate on the PR's test environment); do not idle on it.
- **A FAIL** that the same run cannot fix by going back to the owning stage, or the outcome's budget or stop rule.

Everything else (writing the spec, planning, coding, proving, checks, review, QA, filing follow-ups) is routine: do it, record it on the issue, and continue. Report at the end of the run or at a stop, not between stages.

## Ground rules
- **Architecture and tech choices need the owner;** only the merger in the profile (squash) or the project's merge bot merges; one task = one PR (`branching` skill). Branch policy: the Flow manager owns it, DevSecOps owns its enforcement, the Reviewer checks every PR.
- **Code** runs in sub-agents. Set the model on each one ([Models](#models)).
- **Steps for the Owner: warnings first.** Every "do NOT do X" goes FIRST, in bold, before the action it guards (e.g. "**DO NOT squash.** Pick Create a merge commit. Then merge."), never after or in the middle. Better: make the wrong action impossible (a setting, a ruleset merge method, a check, or a branch shape where every button gives the same result).
- **Look before you ask.** Every hat reads the repo, the profile and the ADRs before asking the owner, and never asks what they already answer. Questions to the owner go one at a time, each with a recommended answer.
- **"Considered and not done"** is a decision too: record it with the reason (ADR or PR).
- **Simulated users** (personas in the profile, optional) are used only in New and Validate. They never write code or review.

## Work tracking: GitHub only
No other tracker. **One GitHub Issue = one work item = one PR** (PR says `Closes #N`).
Every issue gets: a clear title (what changes, for whom), the GitHub issue **Type** field (Feature, Bug or Task; not a label),
and its `stage:` label. No grouping labels: AI work carries a body line `Areas: ai`, multi-tenant work
`Areas: multi-tenant` (comma separated; `ready.guardrails` and `ready.tenant` read it).
If part of an outcome, it links as a sub-issue to its `outcome` issue. PRs get `Closes #N`, and a branch named `claude/<type>-<issue>-<topic>` (`branching` skill).

**Hand-over artifacts** live on the issue as a headed comment (templates in [artifacts.md](references/artifacts.md)).
ADRs stay files. Nothing else is committed for hand-over.

## Labels
- `stage:new`, `stage:ready`, `stage:build`, `stage:validate`, `stage:deliver`, `stage:operate`
- `blocked` (with the reason in a comment)
- `source:operate` (a new issue born from an incident, alert or toil)

## WIP limits
Defaults, the profile overrides: New 3, Ready 3, Build 2, Validate 1, Deliver 1.
Operate has no limit, but incidents pre-empt everything. Finish before you start: pull new work only when a stage is under its limit.

## Stages
New → Ready → Build → Validate → Deliver → Operate

### 1. New: problem and solution discovery
- **Roles:** Researcher (repo and evidence), Skeptic (should it be built at all), Product owner (value; picks the approach with the owner). Shift-left: Compliance flags personal data, a regulated domain or AI use; DevSecOps flags ops and security risk.
- **In:** an idea, pain point or assumption, as an issue labelled `stage:new`.
- **Does:** `discovery` skill. Looks in the repo before asking, attacks the premise, interviews the owner one question at a time (each with a recommended answer), then compares 2 or 3 approaches.
- **Hand-over:** Problem & Premise Brief.
- **Exit checklist:** repo checked first; premise attacked with a verdict; problem, users and evidence written; non-goals and success signal; no open interview points; shift-left flags answered (security, privacy, compliance, AI, ops); 2 or 3 approaches plus do nothing, one recommended; brief approved by the owner.
- **Gate:** the owner approves the brief and picks the approach.

### 2. Ready: specced, ready for work
- **Roles:** Spec writer, UX, Architect, Compliance.
- **In:** an issue with a chosen solution.
- **Does:** `spec` and `ux` skills, plus `architect` and `compliance` for the questions they own.
- **Hand-over:** Spec.
- **Exit checklist (Definition of Ready):** user story; acceptance criteria that a program can measure (each names its test or metric and threshold; one that cannot, or cannot be proven by real run evidence, fails Ready; subjective points become a measurable proxy or a non-criterion note, except UX and tone, which pass with a written rubric that a reviewer other than the author checks); out of scope; non-functional needs (security, privacy, compliance, ops and SLO); test plan that names the level per criterion (`testing` skill); UX notes; design sketch if needed; ADR link for any new tech; small enough for one PR.
- **Gate:** the owner approves the spec.

### 3. Build: make it, and prove it meets the bar
- **Roles:** Developer (sub-agent), Architect (plan check), DevSecOps (security check in the pipeline), Compliance (check against the spec), Reviewer (a fresh agent).
- **In:** a `stage:ready` issue.
- **Does:**
  1. *Plan:* a short plan on the issue (files, tests, risks). Architect checks it; any new component or tech gets an ADR and the owner's decision first.
  2. *Code:* a sub-agent on `claude/<type>-<issue>-<topic>`. Tests first: a bug fix starts with a failing test.
  3. *Prove it:* run build, tests and lint, and paste the output in the PR. A green build alone is not proof; run the real thing where possible.
  4. *Check:* `devsecops` security check, `compliance` check against the spec, UX check for user-facing work.
  5. *Self-check:* before pushing, run the `self-check` skill on the PR (and on any other hand-over, such as a gate comment or owner question).
  6. *Review:* `reviewer` skill, a fresh agent.
- **Hand-over:** the PR, with plan, proof (pasted output) and review answers.
- **Exit checklist (Definition of Done):** CI green (the named test jobs for each level in the plan pass); proof pasted per criterion as real run output (never assertion or code reading); every acceptance criterion has a test or a run; security and compliance checks done; review findings answered; pre-PR self-check passed; for user-facing work the `a11y` automated check is green (0 serious or critical violations); docs and ADR updated; operator steps listed; every decision made in the PR meets the definition of done for a decision (enforcing check exists, wired into a workflow or CronJob, ran for real, run link posted where it was decided).
- **Gate:** the merger squash-merges, or not; where a merge bot lands the PR, it lands on green checks and an independent QA PASS.

### 4. Validate: works end to end in test
- **Roles:** QA, simulated users (if the profile has them). QA runs in a **separate agent or thread** from the developer, on a **different model where the project has more than one**.
- **In:** an open PR (a test environment runs its head) or the merged PR on `main`.
- **Does:** `qa` skill. Runs the acceptance criteria end to end in the test environment (profile) and records evidence. Every bug found becomes a failing test and a new issue.
- **Hand-over:** QA report (`Built by:` and `QA by:` lines; the `validate.qa-report` check verifies it and independence).
- **Exit checklist:** run independently of the developer (separate agent or thread, other model if there is one); a verdict per acceptance criterion with observed run output pasted as evidence; bugs filed; regression checks pass; for user-facing work the `a11y` running-app scan and manual checks pass; no open FAIL.
- **Gate:** passes on PASS. A FAIL goes back to Build.

### 5. Deliver: to prod, safely
- **Role:** Release manager (`deploy` skill), with `devsecops` and `compliance` records.
- **In:** validated work on `main`.
- **Does:** the release batch moves `release`; the GitOps controller syncs. The agent prepares the release; it ships only through Git, and any prod access is short-lived and narrow, with no credentials stored in the repo. Rollback is one rehearsed step.
- **Hand-over:** Release note, rollback step, and Ops hand-over (what to watch, SLO, runbook link, data and compliance records updated).
- **Exit checklist (Definition of Done):** release note written; rollback step named; ops hand-over complete; records updated; the owner authorised the release; live and healthy; every rule decided in this release is alive (see Definition of done for a decision below).
- **Gate:** the owner authorises each prod release and does the operator steps only they can do; agents may use `kubectl` beyond read-only checks only where the profile grants it (see `devsecops`). The issue closes when the Deliver to Operate gate passes.

### 6. Operate: run it, learn from it
- **Role:** DevSecOps in the SRE hat; Compliance for breach handling and access reviews.
- **In:** a delivered release and its Ops hand-over.
- **Does:** watches, alerts, incidents, SLOs and error budgets, blameless postmortems, access reviews, patching, backup checks. Operate works on its own issues (`stage:operate`). Every incident, and every recurring alert or toil, becomes a new `stage:new` issue labelled `source:operate`. Each incident adds a regression test.
- **Hand-over:** Incident report or postmortem; SLO review.
- **Exit checklist (per incident):** service restored; timeline written; cause and contributing factors named; regression test added; follow-up issues filed with `source:operate`.
- **Gate:** none to leave. The loop closes by feeding New.

### Definition of done for a decision (every role, every stage)
A rule agreed in chat or on an issue is not done until it runs. A decision is only done when its enforcing check exists, is wired into a workflow or CronJob, has run for real once, and the link to that run is posted where the decision was made (issue, ADR or PR). Declare it in `.botvaerk/rules.json` (judged from the base commit, so a PR cannot loosen its own rules); the `any.rules-alive` check and `doctor` (role liveness) flag a rule that has no recorded decision, no enforcement, names a check or workflow that does not exist or is not wired into a workflow, has no real GitHub Actions run link, has not run within `max_age_days`, or is decided without its run link posted. Prose alone never closes a decision. `params.any.rules-alive.report_only: true` (flags WARN instead of FAIL) is a temporary state, not a way to be done: it must carry an owner and a removal date (`report_only_reason` next to it in `.botvaerk/config.json`, see toolkit/README.md), and a rule that is only reported is not alive.

### Learn: every miss becomes a rule
Runs after any escaped bug, incident or owner correction, in the step where the miss happened (not only in Operate).
1. **Name the miss:** what went wrong, which step should have caught it, and why it did not.
2. **Add the rule** to that step's skill, or better a script, CI check or blocking hook, so it cannot be skipped. Prose is the weakest form; where the check is deterministic it must be a script or hook (agree it with the owner first).
3. **Bug? Add a regression test** at the lowest level that reproduces it (`testing` skill).
4. **Generalise** (see the principle above): look for the same miss in sibling steps and skills.
5. **Place it:** a context-agnostic rule goes to Botværk (a PR to this repo); a rule specific to the project or its domain stays in the project's repo (its own skill or the profile). Anything that can live in Botværk should; project specifics never leave the project.
6. **Say so** in the PR or issue: one line naming the miss and the rule that now covers it.

Worked example: parallel PRs kept conflicting because each appended to the same `## Unreleased` changelog section. The rule that now covers it: avoid shared append-points across parallel PRs. Each PR adds its own changelog fragment file, a new CI check gets its own workflow file, one file per item replaces a shared list, and indexes are generated or replaced by a pointer to the folder. When planning several PRs at once, list the files each will touch and check the overlap first (`branching` rule 8). The fix for the changelog itself is a script and a CI check, not prose.

Stages or gates the project does not use are listed in the profile.

AI features walk six guardrail layers and multi-user systems answer tenant isolation: `guardrails` skill and the `architect` dimensions.
Where each stage runs (local, sandbox, test, staging, prod) and what stability each tier promises: `architect` skill (`references/environments.md`).
A throw-away environment for a spike, an e2e run across parts, or a destructive test: `devsecops` skill (`references/sandbox.md`).

## Learning at the point of failure
Reflexion loop (ADR 0165; ledger format in `learning/ledger/README.md`). Every thread brief and every QA retry carries these steps:
- **Before starting:** `python3 scripts/learning_ledger.py select --role R --area <task kind> [--files F1,F2]`. Read the result (soft budget about 2,000 words).
- **At a QA FAIL, red CI or an owner correction:** `python3 scripts/learning_ledger.py record --id ID --role R --area A --trigger {qa-fail,ci-red,correction} --class {lesson,check} --what "..." --why "..." --next "..."`. Use the same id for the same problem, so the count rises. `--next` must be a concrete step (4+ words, not "be careful"). A project sets `LEARNING_LEDGER` and `LEARNING_MISSES` to use its own private files.
- **Triage:** a repeated mechanical slip (wrong flag, broken snippet, bad path, quoting) is class `check`: it ends as a lint or script check. A wrong approach is class `lesson`: it ends as a playbook rule. A one-off fumble fixed in the same turn is recorded as nothing. A lesson that only says "be careful" or "double-check" is rejected: name the concrete step to do differently.
- At 2 occurrences `python3 scripts/learning_ledger.py promote` prints the next step (a ready lint/check issue, or a playbook rule).

## Token cost
Every wake re-reads the whole thread, so cost grows with thread length and wake count.
- **Done = resolve the thread.** Its owner resolves it in the turn the work ends. Follow-ups, rework after merge and new topics start a fresh, small thread with a short brief (issue and PR links, what to do); never reopen a long one. Never wake an idle thread just for status.
- **Never poll, never re-check on a timer inside a turn.** To wait for CI or reviews, in order of preference: (a) subscribe to the PR's activity (events wake you when checks finish or a review arrives) and end the turn; (b) where there is no subscription, start ONE background run of Botværk's `scripts/wait_for_checks.py --repo OWNER/REPO --ref <sha or branch>`, which sleeps between REST calls itself (no model tokens) and prints one line (`checks: all green`, `checks: failed: <names>` or `checks: timeout`, exit 0, 1 or 2); (c) a long queue changes nothing: do not look again until woken. Use REST (`gh api`); GraphQL and `gh pr` are refused in some environments.
- **Right-size QA:** the QA model follows the change's tier ([qa skill](../qa/SKILL.md#qa-tier-and-model)).

## Models
One rule: pick by the kind of task, not by role.
- **Small model (low effort) watches:** polling, reading logs and CI, status checks, copying results.
- **Mid model does:** code, chart and playbook edits, routine ops, applying a known fix.
- **Top model decides:** design and ADRs, security trade-offs, diagnosing unclear failures, the review before merge, and talking with the owner.

Start on the cheapest that fits. When decide-work (design, ADR, diagnosis) turns into do-work (code, chart or routine edits), hand the do-work to a new session or sub-agent on the lower tier; a running session cannot switch model. Step up one level when the task is ambiguous or can't be undone, or after a failed attempt. Set the model on every sub-agent and Remote Control session. Model names and cost rules are in the profile.

| Role | Default | Step up to ... when |
|---|---|---|
| Discovery (New) | Top | none |
| Spec (Ready) | Top | none |
| UX | Top | none |
| Architect | Top | none |
| Compliance | Top | none |
| Flow manager | Small to collect the numbers | Top for the review conclusion |
| DevSecOps (Build) | Mid (CI and chart work); Small for watching | Top for an unclear failure, a security trade-off, or anything that can't be undone |
| Build (code) | Mid | Top when the spec is unclear or after 2 failed attempts |
| Self-check (any handoff) | Small | Mid for spec/ACs |
| Reviewer | Top for the review before merge | Mid is enough for a tiny docs-only PR |
| QA (Validate) | By tier, see the `qa` skill | Top to judge pass/fail when borderline |
| Deliver (deploy) | Small to watch the batch and the controller; Mid for release steps | Top for rollback decisions |
| Operate (SRE) | Small to watch; Mid for routine fixes | Top for incidents and postmortems |

A deep-tier change (see the `qa` skill) is still built on a model other than Opus, even after the step up, so the Opus QA stays independent.

## Outcome loop
For an owner-given outcome the agent loops through the stages alone and asks the owner only when a decision is uncertain. See the `outcome-loop` skill.

## Considered and not done
- **Several agents, one per role:** more setup and hand-off loss; one agent switching hats is enough.
- **Another tracker:** a second source of truth drifts; GitHub issues only.
- **Auto-merge:** the merger stays human. Revisit when checks are enforced and trusted.
- **Sprints and estimates:** Kanban pull with WIP limits gives flow without ceremony.
- **Committing hand-over documents:** they go stale in the repo; the issue is the record. Only ADRs are files.

- **An engine check that the tag is present on gate comments:** gate comments are written via agents and the tag is an advisory voice convention enforced by `self-check`. Revisit if tags are missed.

## Sources
- Anthropic, [The AI-native SDLC playbook](https://claude.com/resources/articles/the-ai-native-sdlc-playbook): each stage commits an artifact the next reads; human gates; tiered prod autonomy; rehearsed rollback.
- [BMAD method](https://docs.bmad-method.org/): role chain, and the QA gate verdicts PASS, CONCERNS, FAIL, WAIVED.
- [GitHub Spec Kit](https://github.github.com/spec-kit/): spec, then plan, then tasks, then code.
- [Kanban Guide](https://kanban.university/kanban-guide/): pull, WIP limits, explicit policies, flow metrics.
- Google [SRE book](https://sre.google/sre-book/table-of-contents/): SLOs, error budgets, blameless postmortems.
- Shift-left (DevSecOps): find security and quality problems at the earliest stage.
- gstack ([office hours](https://github.com/garrytan/gstack)): forcing questions about demand and the status quo, premise challenge, one question at a time, alternatives before a plan.
- pstack ([deep dive](https://flaviocopes.com/pstack), [playbooks as factories](https://alexop.dev/posts/pstack-playbooks-as-factories/)): one playbook per job, attack the premise before building, proof over green builds, separate verifier.
- Outcome loops: [Yuval Yeret](https://yuvalyeret.com/blog/ai-agent-completion-goals-aim-at-outcomes/), [loop-driven development](https://ai-checker.webcoda.com.au/articles/loop-driven-development-claude-code-loops-goals-2026), [Ralph loop](https://leanware.co/insights/ralph-wiggum-ai-coding): state in git and issues, separate checker, turn caps, escalate on judgment calls.
