---
id: stale-pr-status
role: any
area: relay, flow
files: scripts/pr_state.py
failure_type: stale-state, relay-claim
status: proposed
usefulness: 0
date: 2026-12-12
occurrences: 3
---
Problem: A relay said a PR was waiting on the owner after it was already merged. This happened 3 times in 2 days.
Change: Stamp every PR status line with scripts/pr_state.py at send time. Relays forward only lines stamped within 5 minutes (pr_state.py --check).
Expected effect: Fewer owner corrections per week.
