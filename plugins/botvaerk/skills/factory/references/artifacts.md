# Hand-over artifacts

Each is a headed comment on the issue. Keep each short. Link, don't copy. ADRs stay files.

## Discovery brief (New)
```
### Discovery brief (#<issue>)
Problem: <one or two sentences>
Evidence: <what shows it is real: quotes, data, links>
Users: <who, how often>
Options: <2 or more, with pros and cons>
Chosen solution: <one, and why>
Early risk flags: security / privacy / compliance / AI / ops: <none or short note>
Open questions:
```

## Spec (Ready)
```
### Spec (#<issue>)
User story: As <who>, I want <what>, so that <why>.
Acceptance criteria: (each can be tested)
- [ ] ...
Out of scope:
Non-functional: security | privacy | compliance | ops and SLO | performance
Test plan: <what is tested how>
UX notes: <wording, flow, states>
Design sketch: <short text or link>
ADR: <link, if new tech>
```

## Build plan (Build)
```
### Build plan (#<issue>)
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
| Acceptance criterion | Verdict (PASS / FAIL) | Evidence |
|---|---|---|
Bugs filed: #...
Regression checks:
Overall: PASS | FAIL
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
