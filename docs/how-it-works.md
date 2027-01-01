# How it works

Botværk is three layers. Each one exists because the layer above it is not enough by itself.

| Layer | What it is | Why it is not enough alone |
|---|---|---|
| Playbooks | Skills that tell Claude how to play each role at each stage | An agent can skip a step it was only told about |
| Checks | Scripts and CI jobs that fail when a step was skipped | A check that nobody wired into CI never runs |
| Liveness | A check that every agreed rule has a check, a workflow and a recent real run | Nothing above it. In this repository it only reports for now |

## The pipeline

```mermaid
flowchart LR
    N[New] -->|owner picks the solution| R[Ready]
    R -->|owner approves the spec| B[Build]
    B -->|merger merges| V[Validate]
    V -->|PASS| D[Deliver]
    D -->|owner authorises prod| O[Operate]
    O -.->|incident becomes an issue| N
```

One issue is one work item and one pull request. The issue carries a `stage:` label and moves left to right only.

| Stage | Roles | Hand-over on the issue | Gate |
|---|---|---|---|
| New | Researcher, Skeptic, Product owner | Problem & Premise Brief | Owner picks the approach |
| Ready | Spec writer, UX, Architect, Compliance | Spec with measurable acceptance criteria and a test plan | Owner approves the spec |
| Build | Developer, Architect, DevSecOps, Compliance, Reviewer | The PR: plan, pasted proof, review answers | Merger or merge bot merges |
| Validate | QA, in a separate thread and on a different model where there is one | QA report with a verdict per criterion | Passes on PASS |
| Deliver | Release manager | Release note, rollback step, ops hand-over | Owner authorises prod |
| Operate | DevSecOps in the SRE hat | Incident report, SLO review | None; it feeds New |

The full playbook is the `factory` skill in `plugins/botvaerk/skills/`.

## Gates

A gate is a comment on the issue with a checklist and a verdict: PASS, CONCERNS, FAIL or WAIVED. The checker is a different hat than the author. Evidence is a link or pasted output. Only the owner can waive. A FAIL sends the issue back to the stage that owns the fix and stops the line there.

The hand-over lives on the issue, not in chat, so the next stage can start in a fresh context and read only the issue. Nothing depends on what an agent happens to remember.

## Roles, and who is speaking

Eight roles each own a domain and every check has exactly one owner role:

| Tag | Role | Owns |
|---|---|---|
| 🧭 Product | product-owner | Is it worth building, and what |
| 🎨 UX | ux | Journeys, accessibility, design system |
| 🛠 Dev | developer | Code, plan, proof, PR hygiene |
| 🛡 DevSecOps | sre | Pipeline, security, release, operation |
| 🏛 Architect | architect | Tech choices, ADRs and architecture documents |
| ⚖ Compliance | compliance | Privacy, regulation, AI guardrails |
| 🔍 QA | qa | Test plan, independent validation |
| 🌊 Flow | flow | Branching, WIP, the flow report |

Every message to the owner opens with the tag of the role that is speaking, so you always know which hat wrote it.

## The check engine

One check is one file with one rule. A check never fetches data and never prints: the runner hands it a context and takes back PASS, FAIL, WARN or SKIP with findings and evidence. That keeps every rule small, testable and easy to read.

```mermaid
flowchart LR
    E[Event<br/>pr, stage-move, release, weekly] --> RN[Runner]
    C[Context<br/>GitHub, local or fixture] --> RN
    T[Trusted root<br/>base commit: config, waivers, project checks] --> RN
    RN --> CH[Checks<br/>one file, one rule, one owner]
    CH --> RP[Report<br/>table in the PR summary, exit code]
```

Checks exist for every stage from Ready to Operate, and some apply at any stage. Run `python3 -m botvaerk_checks list` in `toolkit/` to see them. Each project switches off the ones that do not fit it, with a reason.

## The trust boundary

An agent that can edit the rules it is judged by has no rules. So on a pull request:

- **The base commit is the trusted root.** Config, waivers, the manifest and every project check that gets executed come from there.
- **The PR head is data.** It is read, never imported or run. A check module that exists only in the head is reported as SKIP until the owner merges it.
- **Rule changes are listed.** When a PR changes config, profile, manifest or checks, the report says so, so the owner sees it before merging.
- **Waivers are the owner's.** A waiver label set by anyone else is ignored and noted.

Details and the known limits are in `toolkit/README.md`, under "Trust boundary".

## Every rule must be alive

Writing a rule down does not make it run. Botværk's definition of done for a decision has four parts:

1. The enforcing check exists.
2. It is wired into a workflow or a scheduled job.
3. It has run for real at least once.
4. The link to that run is posted where the decision was made.

A project lists its agreed rules in `.botvaerk/rules.json`. The `any.rules-alive` check reads that file from the base commit and flags any rule with no enforcer, no wiring, no real run or a run that is too old. Offline it says UNVERIFIED, which is a warning and never a pass.

## Independent QA

The model that wrote the code is the worst judge of it. In Validate, QA runs in a separate agent or thread, on a different model where the project has more than one. The QA report carries `Built by:` and `QA by:` lines and a verdict per acceptance criterion with observed output. The merge gate and the `validate.qa-report` check read the report and compare the names on those two lines, and the merge bot will not land a `claude/*` PR without a passing report (on by default). This proves that the report names a different model, not who wrote it. The report must also carry `Reviewed head: <sha>` naming the PR's current head, so a push after QA needs a new QA (`lint-qa-report` flags a missing line). Every `Built by:` line is read and QA must differ from all of them. Process rule: avoid mixed-model builds. If the orchestrating thread must edit, a builder subagent applies the change instead. Never rewrite or hide a `Built by:` line to pass a gate. If several models did build, list each as its own `Built by:` line: QA must differ from all of them in model (the merge gate checks the model; `validate.qa-report` also checks the thread), and on a deep diff the QA model must be the strongest of Opus, Sonnet and Haiku that did not build (builders Opus and Sonnet: Haiku or Fable), with a finding that names the weaker-than-ideal trade-off.

## From many small PRs to main

Agents open small PRs faster than a person can review them. In the trunk flow a merge bot lands them on `main`, so human review goes to where it matters.

```mermaid
flowchart LR
    P1[claude/fix-12-...] --> MB{Merge bot<br/>checks green<br/>QA PASS<br/>label merge:ready}
    P2[claude/feat-14-...] --> MB
    P3[claude/chore-15-...] --> MB
    MB --> T[Test merge<br/>main-test/n]
    T -->|green: fast-forward| M[main]
    P4[PR on protected paths] --> O[Owner reviews and merges] --> M
```

- The merge bot treats the `merge:ready` label as a request, not a permission. It re-reads the checks and refuses with a comment that names the reason.
- The same merge bot serves every project, and one bot does all the merging.
- PRs that touch workflows, `.botvaerk/`, `toolkit/` or other protected paths are refused by the bot and go to the owner (unless the project opted in to `land_protected`).
- Each group is tested on a temporary branch first, and `main` moves only to the exact commit the checks ran on. If `main` still goes red, the bot re-runs the checks once, then reverts the merge and labels the PR.

Details are in `toolkit/docs/trunk-flow.md`.

## Models by task

A small model watches (logs, CI, status). A mid model does (code, routine operations). A top model decides (design, ADRs, unclear failures, the review before merge). It steps up one level when a task is ambiguous, cannot be undone, or has already failed once. The table per role is in the `factory` skill.

## Platforms

The core of the checks and bots talks to the code platform through one small interface ([forge-seam.md](forge-seam.md)), so it is ready for other platforms. GitHub is the only plug-in, so GitHub is what works today. The plugins are made for Claude Code.

## Project profile

The playbooks are generic. Each project's `.botvaerk/profile.md` overrides them: owner, merger, areas, gates, WIP limits, environments, compliance regimes, model names and cost rules. Anything specific to one product stays in that product's repository.
