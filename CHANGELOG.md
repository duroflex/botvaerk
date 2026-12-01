# Changelog

## 0.3.0
- New `environments` skill: tiers (local, sandbox, test, staging, prod) with stability targets, data rules, parity, promotion by image digest and alerting.
- Profile template: environments table gains "Stability target" and "Data" columns and a "not yet" line.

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
