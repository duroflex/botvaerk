---
id: monthly-github-hygiene
role: flow-steward
area: hygiene
files: .github/workflows/reusable-monthly-cleanup.yml
failure_type: stale-items
status: proposed
usefulness: 0
date: 2026-12-12
occurrences: 1
---
Problem: Stale branches, runs, issues and draft PRs piled up because nobody owned the clean-up.
Change: Run a monthly GitHub hygiene pass with a named owner who closes or fixes what it lists.
Expected effect: Less noise in the repo and fewer stale items found by accident.
