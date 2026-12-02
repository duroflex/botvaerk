---
name: self-check
description: "Throw-away small-model check before any handoff or outward step. Use before a PR, an issue or gate comment, a spec or acceptance criteria, a decision card, an ADR, a deploy or release step, a new third-party artifact or a message to the owner."
---

# Self-check

Read `.botvaerk/profile.md` first; it overrides defaults here (model names, standing rules).

Before anything leaves your hands for another hat, a reviewer, a system or the owner, a cheap throw-away subagent checks it against a short checklist for that kind of output. You fix what it finds, then proceed.

## The pattern
1. Pick the checklist for the output kind in [references/checklists.md](references/checklists.md).
2. Spawn a throw-away subagent on the small-tier model (the profile maps the tier to a concrete model, e.g. a Haiku-class one). Step up one level only if the check needs judgement (the spec and acceptance criteria checklist uses Mid).
3. It gets **only the artifact and the checklist**, never the whole conversation. Read-only: no edits, no tool use beyond reading.
4. It returns `PASS` or findings, one line each.
5. Fix the findings and re-run once. Still failing: report to the owner instead of proceeding.

## Project additions
The profile's "standing rules" and the owner's rules are added to the relevant checklist for that run.

## What it is not
Cheap, mechanical and advisory. It does not replace the Reviewer, QA, CI, the guard hook, the gates or the owner. A PASS is not proof.

## Considered and not done
- No self-check for pure chat answers or read-only lookups: nothing leaves the conversation and nothing changes.
- No self-check for trivial internal notes (scratch files, progress lines): the cost outweighs the risk.
