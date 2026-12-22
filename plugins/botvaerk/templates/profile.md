# Project profile

Copy to `.botvaerk/profile.md` in your project. The Botværk skills read it first; it overrides their defaults.
Delete what you don't use.

## Owner
- Name and how to address them (e.g. "boss", a first name):
- Decides: architecture and tech choices, gates, prod releases.
- Who merges (squash only):

## Areas
Area names, used as CODEOWNERS `# area: <name>` headers and on issue `Areas:` lines, not as labels (e.g. app, platform, factory, discovery):

## Stages and gates
Which of New, Ready, Build, Validate, Deliver, Operate apply, and the gate at each (who approves):
- New:
- Ready:
- Build:
- Validate:
- Deliver:
- Operate:

Defaults: owner gates at New to Ready, Ready to Build, Build to Validate (merge) and Deliver (prod release). Validate to Deliver and Deliver to Operate pass on PASS alone. Change them here.

## WIP limits
Defaults: New 3, Ready 3, Build 2, Validate 1, Deliver 1. Operate: none, incidents pre-empt everything.
- New: 
- Ready: 
- Build: 
- Validate: 
- Deliver: 

## Compliance regimes
Which rules apply, and where the evidence lives (e.g. GDPR, ISO 27001-shaped ISMS, EU AI Act, NIS2, sector rules, licence policy). Also who the DPO or lawyer is:
- Regimes:
- Records (processing, risk register, access reviews):
- Breach contact:

## Simulated users (optional)
Personas for New and Validate. One line each: who they are, what they care about.

## Tone and product rules (optional)
Rules every answer or UI text must follow.

## Environments
| Env | Where | GitOps tool | Deploy trigger | Stability target | Data | Notes |
|---|---|---|---|---|---|---|
| local | | | | best effort | synthetic or own | |
| sandbox | | | | none, lives as long as its PR | synthetic only | |
| test | | | | may break, reset | synthetic only | |
| staging | | | | 99% monthly | synthetic or anonymised | |
| prod | | | | SLO (e.g. 99.5% monthly) | real | |

Tiers not yet built ("not yet", with the reason; see `architect` skill, `references/environments.md`):

Release workflow name and schedule:
Branches: protected (default main, release), prefix (default claude/). Mirror them in `.botvaerk/config.json`.

## Sandboxes (optional)
Per-PR environments that live as long as the PR (`devsecops` skill, `references/sandbox.md`). Templates: [`examples/sandbox/`](https://github.com/duroflex/botvaerk/tree/main/examples/sandbox) in the Botværk repo.
- Enabled: yes / no (if no, say why)
- Generator (default: Argo CD ApplicationSet `pullRequest`; or the Flux or other equivalent):
- Token secret name (read-only GitHub token for the generator):
- Caps (defaults: 2 CPU, 4 GiB memory, 10 GiB storage per sandbox):
- Max open sandboxes (default 2):
- Guard-rails chart path and release branch:
- Tech: namespace per sandbox (default) / vcluster (needs its own ADR: link)
- Where they run (cluster, which environment tier hosts them):
- AppProject, ApplicationSet and alerts applied by whom, and when:

## Cluster access
Default: none. Agents run read-only `kubectl` checks and propose any other command for the owner. To let agents diagnose and heal with `kubectl`, name the clusters here (production included only if you mean it). Lasting changes still go through a PR and GitOps. Use short-lived, narrow credentials, none stored in the repo.
<!-- Example (default off, uncomment to grant):
- kubectl grant: diagnose and heal on `<cluster-name>` (prod: yes / no)
-->
- kubectl grant: none

## Test jobs in CI
The named CI jobs that must be green (`testing` skill). Command or job name per level, or "none yet" with the reason:
- Unit:
- Integration:
- End to end (test environment):

## Decisions (ADRs)
Directory (default `docs/adr/`):

## Project skills
Skills that extend the generic ones (threat model, cluster watch, test slot, discovery, spec, ux, compliance, flow, reviewer, qa):
- `devsecops`: 
- `deploy`: 
- `discovery`: 
- `spec`: 
- `ux`: 
- `compliance`: 
- `flow`: 
- `reviewer`: 
- `qa`: 
- `testing`: 

## Standing defaults
Rules the architect applies (e.g. preferred image base, free and local only, data residency):

## Sensitive data
What counts as sensitive here (used by the devsecops impact rating):

## Operator steps (optional)
Manual steps the owner must run after a merge. DevSecOps checks each change against this table and lists the steps that apply.
| Changed files (pattern) | Step | Shell | Command | Success looks like |
|---|---|---|---|---|
| `<path/glob>` | `<what to do>` | `<PowerShell or Ubuntu/bash>` | `<exact command, absolute paths>` | `<expected output>` |

## Models and cost rules
Model per tier (small, mid, top), paid APIs allowed or not, budget caps (turns per outcome, CI runs per day):
