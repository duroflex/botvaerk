# Changelog

## 0.4.0
- Directory-ready: `botvaerk` now has no hooks and only Markdown, JSON, YAML and PNG files, plus a plugin icon (`.claude-plugin/icon.png`).
- The git guard hook moved to the new companion plugin `botvaerk-guard` (0.1.0) in the same marketplace. Install: `/plugin marketplace add duroflex/botvaerk`, then `/plugin install botvaerk-guard@botvaerk`. It still reads `.botvaerk/config.json`, so existing projects keep working.
- `branching` skill: enforcement by hook is optional; without it the rules apply as instructions plus GitHub branch protection.
- Sandbox YAML templates: comments moved onto their own lines (no behaviour change).

## 0.3.0
- Six stages: Operate added after Deliver. DevSecOps owns it (SRE hat): SLOs and error budgets, incidents, blameless postmortems, access reviews, patching, backup checks. Incidents and recurring toil feed New with `source:operate` issues.
- Factory: roles per stage, exit checklists, hand-over artifacts on the issue, gate comments (PASS, CONCERNS, FAIL, WAIVED), WIP limits, new labels (`stage:deliver`, `stage:operate`, `source:operate`), principles (one agent many hats, shift-left, Lean with Kanban, left to right only, owner gates). `stage:delivered` is replaced by `stage:deliver`.
- Factory references: `gate.md` and `artifacts.md`.
- New skills: discovery, spec, ux, compliance, flow, reviewer, qa.
- Deploy ends with a Release note and Ops hand-over; outcome-loop respects gates and WIP limits; architect also works in Ready.
- Profile template: Operate gate, WIP limits, Compliance regimes, project skill slots for the new roles.
- New `environments` skill: tiers (local, sandbox, test, staging, prod) with stability targets, data rules, parity, promotion by image digest and alerting.
- Profile template: environments table gains "Stability target" and "Data" columns and a "not yet" line.
- New `sandbox` skill: throw-away namespaces with caps, an expiry, a reaper and a "prove clean" proof on the issue. Templates in `templates/sandbox/` (RBAC, ValidatingAdmissionPolicy, namespace guard rails, reaper CronJob).
- Profile template: optional "Sandboxes" section.

## 0.2.1
- DevSecOps: "Read-only checks without a prompt", a pinned read-only wrapper as the one allow-listed door for ops checks.

## 0.2.0
- DevSecOps lists operator steps after a merge, in the PR and the reply, and follows up until the owner confirms each one.
- Profile template: optional "Operator steps" trigger table.
- Deploy skill points to it.

## 0.1.0
- Initial Botværk (`botvaerk`) plugin, extracted from voresborn.
- Skills: factory, outcome-loop, architect, devsecops, deploy, branching.
- Hook: git guard with optional `.botvaerk/config.json`.
- Templates: project profile and hook config.
- Licence: Apache 2.0 (LICENSE, NOTICE).
