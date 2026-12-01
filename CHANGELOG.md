# Changelog

## 0.3.0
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
