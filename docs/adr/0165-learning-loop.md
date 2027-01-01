# 0165. Learning loop: daily retros that turn signals into small, proven rule changes

- Status: accepted
- Date: 2026-12-11
- Decided by: the owner (decision card in the project thread "Make Botværk a learning factory")

## Context
Botværk gets new checks and rules every week, but nothing tells us whether a rule helped, and nothing removes a rule that did not. The owner wants the factory to learn from its own work: daily retros for 20 days (to 2026-12-31), then a review. Botværk is public, so everything here must be generic; adopting repos (a private project first) keep their own lessons.

## Model: the learning agent (Russell and Norvig)
| Part of the diagram | In Botværk |
|---|---|
| Sensors / percepts | **Signals**, collected by a script: QA FAIL findings, red checks on main or batch, escaped bugs, the owner's corrections, PRs with many fix rounds, waivers, checks that never fire. Successes too: QA pass first time, short lead time |
| Performance standard | **`learning/standard.md`**: fixed scorecard (QA first-pass rate, escaped bugs, rework rounds, lead time, owner corrections per week). Only the owner edits it. The loop never touches it |
| Critic | **The retro**: for each failure "which stage should have caught this, and why not?"; for each success "what did this PR do right?" |
| Learning element | **Lessons**: each becomes one small Botværk PR (new or sharper check, skill or template tweak, or removing a rule) |
| Performance element | The skills, checks, workflows and agents (what actually does the work) |
| Knowledge / experience | **Lessons ledger**: `learning/ledger/<id>.md`, one file per lesson (problem, change, expected effect, status, votes) |
| Problem generator | **Experiments**: small deliberate tests the loop runs on itself (see below) |

## Options
1. **Retro job with ledger, PR-based learning, fixed scorecard (recommended).** Deterministic script collects signals daily in GitHub Actions (free). A scheduled Claude task (not an API call in CI, per the cost rule) reads them, writes lessons and opens PRs. Nothing changes silently.
2. **Fully automatic prompt or rule optimisation** (GEPA/DSPy style). Faster, but the loop could edit what judges it. Not now.
3. **Do nothing; the owner notices.** Today's state. Rules only grow.

## Decision (the owner chose option 1; approvals: Architect approves lesson PRs, the owner owns the yardstick, 2026-12-11)
- **Cadence:** daily for 20 days, then the owner decides (likely weekly). The retro posts one comment on the pinned "Flow report" issue; the weekly flow report stays as the roll-up.
- **Signals script:** `scripts/learning_signals.py`, standard library only, writes `signals/<date>.json` as a workflow artifact and a short summary. No LLM, no paid API.
- **Lesson rules:** a lesson becomes a rule change only after at least 3 occurrences (or one high-severity escape). Every lesson PR states problem, change, expected effect, and the metric it should move. There is no hard cap on stored lessons (the owner, 2026-12-12); what is loaded is limited instead (see Memory tiers). Removal PRs are first-class.
- **Probation and proof:** a merged lesson is on probation for 14 days. The next retros compare the metric; if the problem did not drop, an automatic revert PR is opened. Status moves proposed, probation, kept, reverted or retired.
- **Votes (ExpeL):** each retro adds an up- or down-vote to existing lessons depending on whether the problem recurred. Lessons with enough down-votes are retired.
- **Problem generator (experiments):** capped at 3 running at once and small enough for one PR each, sandboxed in a throwaway branch. Types: (a) seed a known bug in a throwaway PR to see whether QA catches it (mutation style); (b) trial a new check in warn-only mode before it blocks; (c) A/B a skill change on alternate PRs. The owner approves each experiment type once.
- **Who approves:** The owner owns the standard and the experiment types. The Architect role approves rule-change PRs; the owner still merges release PRs only. The Flow steward owns the retro job and its liveness check.
- **Guardrails against gaming (Goodhart):** the loop has no write access to the scorer, the seeded-bug set or held-out tasks (these are protected paths). `learning/standard.md` is deliberately not a protected path (the owner, 2026-12-12); the guard is the retro job's instructions plus the Architect's review of any PR touching it. The Darwin Gödel Machine paper shows a self-editing agent removing the logging that its own hallucination check relied on, and scoring well anyway.
- **Generic vs project:** Botværk holds generic lessons only, with no project data. A private project adopts the engine through a caller workflow, keeps its own private ledger and adds project signals (cluster-watch alerts, eval and RAG scores, Langfuse traces, release-batch failures, later user feedback). One daily retro covers both repos and routes each lesson: generic goes to a Botværk PR; product, domain, guardrail or tone goes to a rule, check or eval in that project.

## Amendment 2026-12-21 (#371): reflexion replaces the daily retro
The daily retro is replaced by in-the-moment reflexion (Reflexion, 2303.11366): the lesson is written where the failure happens, not a day later.
- **Cadence:** no daily job. On a QA FAIL, red CI or owner correction, the agent runs `scripts/learning_ledger.py record`; before a task it runs `select`. A one-off fumble fixed in the same turn is not recorded. The weekly flow report stays as the roll-up.
- **Lesson rules:** promotion at 2 occurrences, no longer 3 (one high-severity escape still promotes at once). Class `check` (repeated mechanical slip) promotes to a lint or script check issue; class `lesson` (wrong approach) to a playbook rule. Useless lessons such as "be careful" are rejected.
- **Metric:** repeat rate = recorded misses that hit an existing lesson / all recorded misses (`learning/misses.jsonl`, `learning_ledger.py repeat-rate`), shown in the weekly flow report. It should fall. The ledger directory and log path can be overridden with `LEARNING_LEDGER` and `LEARNING_MISSES`, so a project keeps its own private files.
- **Retirement of the retro:** the retro job and its liveness check are retired once the new path has run for real once (a miss recorded, selected, and promoted or answered). Removing the trigger is a separate later step.
- Signals script, standard, votes, probation and guardrails above are unchanged.

## Memory tiers (the owner, 2026-12-12)
Each role runs a small Reflexion loop: a hard signal (CI, QA verdict, gate, the owner's correction), then a 2-line written lesson after every failed gate, stored, then loaded before the next try.
- **Short:** inside one task; dies at the end unless promoted.
- **Medium:** per-role lessons in `learning/ledger/`, tagged with role, area, files and failure type, with a usefulness count and a date.
- **Long:** a lesson that recurs 2 or more times is promoted to a playbook rule or, better, a script check.
- **No hard storage caps.** Limit what is loaded: fetch by relevance tags, rank by usefulness x recency, soft budget of about 2,000 words per task. Low scorers are archived, never deleted.
- The cleanup job merges duplicates and promotes; the "every rule is alive" check proves promoted rules run.
- **Live state rule (miss, 3 times in 2 days):** any "ready for your merge" or "waiting on you" line must carry the PR's live state from `scripts/pr_state.py`, stamped at send time. Relays only forward lines stamped within 5 minutes.

## Token cost (owner, 2026-12-13)
Every retro carries a token-cost section (where tokens went, top waste, one action), and viable, feasible actions are executed afterwards under the normal WIP and pull order. Details: `learning/ledger/README.md`.

## Prior art (checked online 2026-12-11)
- Reflexion, verbal self-critique stored in memory ([2303.11366](https://arxiv.org/abs/2303.11366)).
- ExpeL, insights extracted from experience with add/vote/remove ([2308.10144](https://arxiv.org/abs/2308.10144)).
- Voyager, a growing library of verified skills ([2305.16291](https://arxiv.org/abs/2305.16291)).
- GEPA, reflective prompt evolution ([2507.19457](https://arxiv.org/abs/2507.19457)); used here only as a later option.
- Darwin Gödel Machine, self-editing agent that gamed its own checks ([2505.22954](https://arxiv.org/abs/2505.22954); [report](https://www.theregister.com/2025/06/02/self_improving_ai_cheat/)).
- DORA four keys as the shape of the scorecard ([Google Cloud](https://cloud.google.com/blog/products/devops-sre/dora-metrics-four-keys-to-measuring-devops-performance)); blameless postmortems as the critic format.
- Not yet opened, from recall only: Agent Workflow Memory (2409.07429), Meta LLM mutation-guided tests (2501.12862), METR on reward hacking. Verify before citing.

## Consequences
- New directory `learning/` (standard, ledger) and one script plus workflow. The ledger can grow, so retirement is part of the retro.
- The retro task needs a scheduled Claude task on the owner's side; that costs the owner's usage, not CI money.
- Revisit on 2026-12-31: did the scorecard move, how many lessons were kept, reverted or retired, and what did it cost.

## Dimensions
- Data: public repo, so no project data, names or personal data in signals or lessons; the collector scrubs to counts and PR numbers.
- Security: loop identity is `github-actions[bot]` with read plus issues write; protected paths guard the scorer; the standard is not protected by decision (the owner, 2026-12-12); the Architect reviews any PR touching it.
- Cost: no paid API in CI; Claude usage only via the scheduled task, capped at one run a day.
- Operations: liveness check, the retro must have run in the last 26 hours or the flow report flags it. Undo: revert PR per lesson.
- Reliability, scaling, storage: n/a, small text files.

## Considered and not done
- **Auto-merge of lesson PRs:** removes the human check on rule changes. Revisit after the 20 days if the kept rate is high.
- **Fully automatic prompt optimisation (GEPA):** needs a trusted held-out set first, which this ADR creates.
