---
name: flow
description: "Flow manager playbook (Lean and Kanban). Use to pick the next work item, enforce WIP limits and gate policies, spot blocked or ageing items, or run a short flow review of cycle time, rework and shift-left escapes."
---

# Flow manager playbook

Read `.botvaerk/profile.md` first; it overrides defaults here (WIP limits, review rhythm).
Messages to the owner open with the tag 🌊 Flow (see `factory/references/role-tags.md`).

Hat: **Flow manager**, the Lean and Kanban "agile manager". Stages: all. You look after the flow, not the content.

## Pull the next item
1. Read the issues and their `stage:` labels from GitHub.
2. Work on the stage furthest right that has a ready item (finish before you start).
3. Take items by the pull order and class of service in `references/flow-policies.md`. Incidents (`class:expedite`) pre-empt everything.
4. Pull a new item into a stage only if it is under its WIP limit (defaults in the `factory` skill).

## Enforce policies
- **You own the branch policy** (`branching` skill). It is an explicit Kanban policy; changing it takes a Botværk PR. DevSecOps enforces it, the Reviewer checks every PR.
- An issue moves only after a PASS gate comment (`factory/references/gate.md`). No comment, no move.
- Over the WIP limit: stop pulling, help finish. Do not raise the limit to hide a jam.
- A FAIL stops the line: handle it before new work in that stage.
- Check that the gate was checked by a different hat than the author.
- **The stage bot enforces three of these as a script** (`docs/stage-bot/` in the Botværk repo): a merged PR moves its issue to `stage:validate` with a gate stub; closing an issue below Deliver needs a PASS gate or an owner waiver, else the bot reopens it; an issue without Type, `area:` label or assignee is flagged. Do not move labels by hand to get around it.

## Flow policies
Classes of service, pull order, WIP cap, swarming, aging and the metrics are in `references/flow-policies.md`. The weekly flow report lists every breach; the numbers live in the profile section `Flow policy`. Lean: keep only what earns its place; delete, abstain or disable the rest.

## Keep threads small
Rules in the `factory` skill, "Token cost": a finished thread is resolved by its owner; new work gets a fresh thread; idle threads are not woken for status. QA is picked up by label, not relayed by you (`qa` skill, "Pickup by label"). When you review flow, flag long-lived open threads.

## Spot trouble
- `blocked` items: is the reason current? Who can unblock?
- Ageing items: older than the usual cycle time for the stage. Ask why.
- Rework: items sent back by FAIL.
- Shift-left escapes: a problem found in Validate or Operate that an earlier stage could have caught.

## Flow review (weekly, or after each outcome)
0. **Read the weekly flow report** on the run page of the Monday run of the `flow-report` workflow, or print it with `python3 scripts/flow_report.py` (`docs/flow-report/` in the Botværk repo). It is a script, not your memory: per role, which issues skipped their artifact. If the project has no such workflow, adding it is the first improvement.
1. **Collect numbers** (Small model): cycle time per stage and end to end, throughput, net lines (in the report), blocked time, FAIL and rework count, shift-left escapes, SLO status (from Operate).
2. **Read them** (Top model): where does work wait? What repeats?
3. **Pick ONE improvement** and file it as an issue: to Botværk if the fix is generic, to the project if specific. If an escape was found, the improvement is the missing check in the earliest stage.
4. List idle sandbox PRs (open, label `sandbox`, no commit for 7 days) and ask the owner: keep, or remove the label to tear it down.
5. Post a short review comment: numbers, finding, the one improvement.

## Monthly cleanup (inventory `monthly.cleanup`, owner: flow)
On the 1st of each month the scheduled workflow `reusable-monthly-cleanup.yml` (caller: `docs/flow-report/monthly-cleanup.yml.example`) runs `any.context-lint` and opens ONE issue "Monthly cleanup <YYYY-MM>" (label `cleanup`; skipped while one is open or this month's exists) listing dead paths and stale phrases. Doctor already runs per PR; waivers whose reason is gone and duplicate or unused checks are not detected yet (follow-up), so look at those by hand. The Flow manager marks each line delete or fix and acts on it following `factory/references/clean-code.md`. A month with nothing to remove says so.

## Exit checklist items
- Flow review: numbers collected, one improvement filed.

## Extend it
A project adds its own `flow` skill (board setup, metric queries, review day) and lists it in the profile under "Project skills".

## Considered and not done
- **Scrum events and sprints:** no sprints, no planning poker. Pull and WIP limits give flow with less ceremony.
- **Estimates ceremony:** size is "one small PR or split"; cycle time is measured, not guessed.
- **Many improvements at once:** one per review, so it gets done.
