# Project profile

Copy to `.botvaerk/profile.md` in your project. The Botværk skills read it first; it overrides their defaults.
Delete what you don't use.

## Owner
- Name and how to address them (e.g. "Dad", "boss"):
- Decides: architecture and tech choices, gates, prod releases.
- Who merges (squash only):

## Areas
`area:` labels used on issues and PRs (e.g. app, platform, factory, discovery):

## Stages and gates
Which of New, Ready, Build, Validate, Deliver apply, and the gate at each (who approves):
- New:
- Ready:
- Build:
- Validate:
- Deliver:

## Simulated users (optional)
Personas for New and Validate. One line each: who they are, what they care about.

## Tone and product rules (optional)
Rules every answer or UI text must follow.

## Environments
| Env | Where | GitOps tool | Deploy trigger | Notes |
|---|---|---|---|---|
| local | | | | |
| test | | | | |
| prod | | | | |

Release workflow name and schedule:
Branches: protected (default main, release), prefix (default claude/). Mirror them in `.botvaerk/config.json`.

## Sandboxes (optional)
Throw-away environments (`sandbox` skill). Templates are in `templates/sandbox/`.
- Enabled: yes / no (if no, say why)
- Tech: namespace per sandbox (default) / vcluster (needs its own ADR: link)
- Caps (defaults: 1 sandbox at a time, 2 h lifetime, 2 CPU, 4 GiB memory, 10 GiB storage):
- Reaper image (project choice, pinned by digest, ADR link):
- Where they run (cluster, which environment tier hosts them):
- RBAC, admission policy and reaper applied by whom, and when:

## Decisions (ADRs)
Directory (default `docs/adr/`):

## Project skills
Skills that extend the generic ones (threat model, cluster watch, test slot, discovery, spec, qa):
- `devsecops`: 
- `deploy`: 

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
