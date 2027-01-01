# Hand-over artifacts

Each is a headed comment on the issue. Keep each short. Link, don't copy. ADRs stay files.

## Problem & Premise Brief (New)
Self-contained: the Ready stage starts in a fresh context and reads only the issue. Copy the facts it needs; link the sources.
```
### Problem & Premise Brief (#<issue>)
Status: awaiting owner approval | approved by <owner>, <link to their comment>
Problem (user's side): <one or two sentences>
Users: <who, how often, what they do today>
Evidence: <behaviour, data, quotes, links>. Missing: <gaps>
Known from the repo: <fact (source)>, ...
Attack the premise:
- Build it at all? <answer, with evidence>
- Reframed problem: <same, or the root problem>
- Hidden scope: <data, permissions, ops, other features>
- Non-code fix: <what exists or could work, or "none, because ...">
- Verdict: build | reframe | non-code fix | don't build | get evidence first
Non-goals: <what this will not do>
Success signal: <how we will know it worked>
Shift-left flags: (each a note and its owning skill, or "none, because ...")
- Security: / Privacy: / Compliance: / AI: / Ops and cost:
Approaches:
1. <name>: what; value; cost; risk; reversible?; cheapest test
2. ...
0. Do nothing: <what happens>
Recommendation: <number>, because <why>
Interview decisions: <question → answer (owner | accepted default)>
Open for Ready: <none, or each point and who answers it>
```

## Spec (Ready)
```
### Spec (#<issue>)
User story: As <who>, I want <what>, so that <why>.
Acceptance criteria: (each one names the test or metric and the threshold, so a program gives pass or fail; each is proven by real run evidence)
- [ ] ...
Out of scope:
Non-functional: security | privacy | compliance | ops and SLO | performance
Test plan: <one line 'AC1 unit ..., AC2 e2e ...', or a '## Test plan' section; per acceptance criterion: level (unit, integration, e2e), what is checked, synthetic data>
UX notes: <wording, flow, states>
Design sketch: <short text or link>
ADR: <link, if new tech>
```

## Build plan (Build)
```
### Build plan (#<issue>)
Built by: <thread> | <model>
Files and changes:
Tests first:
Risks:
New component or tech? <no, or ADR link>
Checks planned: security | compliance | UX
```

## QA report (Validate)
```
### QA report (#<issue>)
Environment and version:
| Acceptance criterion | Verdict (PASS / FAIL) | Evidence (pasted real output, metric, log) |
|---|---|---|
| AC1 | PASS | <pasted output> |   <- one row per criterion, result exactly PASS or FAIL, no other criteria
Bugs found: <#N for each bug filed, or none>
Regression checks:
Overall: PASS | FAIL   <- keep exactly one word: PASS or FAIL (the gate rejects the placeholder)
QA by: <thread> | <model>   <- differs from 'Built by:' in thread and model
Reviewed head: <full sha of the PR head you checked>   <- the release report flags QA of an older commit
```

## Release note and Ops hand-over (Deliver)
```
### Release note (#<issue>)
What changed, for whom:
Rollback step: <one step>

### Ops hand-over
What to watch: <metrics, logs, alerts>
SLO: <target, error budget>
Runbook: <link>
Records updated: <data map, risk register, others>
```

## Incident report or postmortem (Operate)
```
### Incident report (#<issue>)  Severity: SEV1 | SEV2 | SEV3
Impact: <who, how long>
Timeline: <times, what happened, what we did>
Cause and contributing factors: <no blame, about the system>
What went well / badly:
Regression test: <link>
Follow-ups: #... (label source:operate)
```

## SLO review (Operate)
```
### SLO review (<period>)
| SLO | Target | Actual | Error budget left |
|---|---|---|---|
Incidents:
Toil and noisy alerts:
Decision: keep | tighten | loosen | freeze changes except fixes
Follow-ups: #... (label source:operate)
```
