# Why it works this way

Each choice is here because the cheaper option fails in a predictable way once an agent does most of the work.

## The choices

- **One agent, many hats, not a swarm.** One agent loads the playbook for the role it is playing. That keeps one line of context and one point of accountability, and it saves the tokens that agents spend talking to each other. Independence comes where it matters: a fresh sub-agent that did not write the code reviews it, QA runs on a different model, and a different hat checks each gate.
- **Human gates at the decisions that are expensive to undo.** Solution, spec, merge and prod release need you (with the merge bot on, merging tested and QA-passed agent PRs is its job; protected paths stay yours). Everything between runs by itself, so you decide without babysitting.
- **Rules are scripts, not prose.** A step with a deterministic expected result (a name pattern, a version match, "this section exists") is a script or a blocking hook. Prose costs tokens every session and the agent can still get it wrong. Playbooks are kept for judgement.
- **A decision is done when it runs.** Not when it is written down. See "Every rule must be alive" in [how-it-works.md](how-it-works.md).
- **Shift left.** Security, privacy, compliance, testability, UX and operability are raised in New, answered in Ready and checked in Build. A finding that first shows up in Validate or Operate counts as a process defect, and the missing check moves earlier.
- **Every miss becomes a rule.** An escaped bug or an owner correction turns into a check in the step where it happened, plus a regression test for a bug. The system should get the same thing wrong once.
- **The issue tracker is the only tracker.** Today that is GitHub. One issue is one work item and one PR, and the hand-over notes live on the issue. The next stage starts in a fresh context and reads only the issue, so nothing depends on chat memory.
- **Lean and Kanban, not sprints.** Work is pulled, WIP is limited per stage, the policies are explicit exit checklists, and the line stops on FAIL. Agents finish work faster than people review it, so WIP limits stop half-done work from piling up.
- **Clean and small by default.** Agents love to add. Every code-writing role makes the smallest change, deletes what the change makes obsolete, and says in the PR what it removes or replaces.
- **"Considered and not done" is a decision.** Every relevant dimension (security, RBAC, secrets, backups, scaling, observability, cost, GDPR) is answered, even when the answer is "not now, because ...". Silence is not allowed.
- **Architecture through ADRs, with the owner.** Agents propose options and a recommendation. You decide, and the ADR records why.
- **Pick the model by task.** A small model watches, a mid model does the work, a top model decides. Quality goes where judgement is needed and cost goes down everywhere else.
- **GitOps and least privilege in operations.** Lasting changes reach a cluster only through a PR and the GitOps controller. Agents run `kubectl` beyond read-only checks only where the project's profile grants it, and then only to diagnose and heal.
- **Generic core, project profile on top.** The playbooks stay project-agnostic and each project's `.botvaerk/profile.md` overrides them.

## What we considered and did not do

- **Several agents, one per role.** More setup and more loss at each hand-off. One agent switching hats is enough.
- **A second tracker.** A second source of truth drifts.
- **Auto-release.** The merge bot may land tested, QA-passed PRs on `main`. What reaches prod stays a human decision.
- **Sprints and estimates.** Kanban pull with WIP limits gives flow without the ceremony.
- **Committing hand-over documents.** They go stale in the repository. The issue is the record, and only ADRs are files.

## Keep CLAUDE.md slim

The same idea applies to your own project. If a rule has a deterministic answer, write "run script X" and let the script decide. Keep CLAUDE.md for judgement and project facts. Which steps in this repository became scripts, and why, is in [scripts-audit.md](scripts-audit.md).

## Sources

- Anthropic, [The AI-native SDLC playbook](https://claude.com/resources/articles/the-ai-native-sdlc-playbook): each stage commits an artifact the next reads; human gates; tiered prod autonomy; rehearsed rollback.
- [BMAD method](https://docs.bmad-method.org/): role chain, and the gate verdicts PASS, CONCERNS, FAIL, WAIVED.
- [GitHub Spec Kit](https://github.github.com/spec-kit/): spec, then plan, then tasks, then code.
- [Kanban Guide](https://kanban.university/kanban-guide/): pull, WIP limits, explicit policies, flow metrics.
- Google [SRE book](https://sre.google/sre-book/table-of-contents/): SLOs, error budgets, blameless postmortems.
- [gstack](https://github.com/garrytan/gstack): forcing questions, premise challenge, one question at a time.
- pstack ([deep dive](https://flaviocopes.com/pstack)): one playbook per job, attack the premise before building, proof over green builds, a separate verifier.
- Shift-left (DevSecOps): find security and quality problems at the earliest stage.
- gstack [office hours](https://github.com/garrytan/gstack) also: questions about demand and the status quo, alternatives before a plan. pstack [playbooks as factories](https://alexop.dev/posts/pstack-playbooks-as-factories/).
- Outcome loops: [Yuval Yeret](https://yuvalyeret.com/blog/ai-agent-completion-goals-aim-at-outcomes/), [loop-driven development](https://ai-checker.webcoda.com.au/articles/loop-driven-development-claude-code-loops-goals-2026), [Ralph loop](https://leanware.co/insights/ralph-wiggum-ai-coding): state in git and issues, separate checker, turn caps, escalate on judgment calls.
