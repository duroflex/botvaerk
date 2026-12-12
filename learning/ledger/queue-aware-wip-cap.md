---
id: queue-aware-wip-cap
role: flow-steward
area: flow
files: .github/workflows
failure_type: wip
status: proposed
usefulness: 0
date: 2026-12-12
occurrences: 1
---
Problem: A fixed limit of work in progress ignored runner queue depth, so more PRs opened while checks already waited.
Change: Make the WIP cap depend on the live queue: stop opening new PRs while runs are waiting.
Expected effect: Lower lead time and fewer PRs waiting on checks.
