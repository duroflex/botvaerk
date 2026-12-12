---
id: batch-sync-fan-out
role: devsecops, qa
area: ci, flow
files: .github/workflows
failure_type: fan-out
status: proposed
usefulness: 0
date: 2026-12-12
occurrences: 1
---
Problem: A batch sync opened 12 sync PRs at once, each running the full check set (botvaerk issue 164).
Change: Open one sync PR per batch, or run the light check set on sync PRs and the full set once on the batch.
Expected effect: Fewer queued runs and shorter lead time.
