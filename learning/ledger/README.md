# Lessons ledger

One file per lesson: `learning/ledger/<id>.md`. Generic lessons only, no project data or names. Nothing is deleted; low scorers are retired. See `docs/adr/0165-learning-loop.md`.

## Format

```
---
id: stale-pr-status
role: flow-steward
area: relay
files: scripts/pr_state.py
failure_type: stale-state
status: proposed
usefulness: 0
date: 2026-12-12
occurrences: 3
---
Problem: what went wrong, in two lines.
Change: the small rule, check or script change.
Expected effect: which scorecard metric should move.
```

| Field | Values |
|---|---|
| `id` | Same as the file name without `.md` |
| `role` | The roles that load it: one value or a comma list (`devsecops, qa`), or `any` |
| `area` | Topic tags used to fetch by relevance (for example `ci`, `relay`, `runner`): one value or a comma list, or `any` |
| `files` | Comma-separated paths the lesson is about; a directory path matches files below it |
| `failure_type` | Short tag, or a comma list, for the kind of failure |
| `status` | `proposed`, `probation`, `kept`, `reverted`, `retired` |
| `usefulness` | Votes: +1 when the problem did not recur, -1 when it did |
| `date` | Last update, `YYYY-MM-DD` |
| `occurrences` | Times the problem was seen |
| `promoted` | Optional. Where the lesson became a playbook rule or script check; set when occurrences reach 3 and it is promoted |

## Loading

`python3 scripts/learning_ledger.py select --role R --area A [--files F1,F2] [--failure-type T] [--budget-words 2000]` prints the lessons to load before a task, best first. Each filter takes a comma list. A lesson is loaded when any given filter shares a tag with it, or its tag is `any`. Order: most matching tags first, then score `max(0, usefulness + 1) x recency` (recency halves every 90 days), then the newest. Loading stops at the soft word budget. `reverted` and `retired` lessons are never loaded. There is no cap on what is stored.

`python3 scripts/learning_ledger.py promote` lists lessons seen 3 or more times that have no `promoted` field yet.

## Token cost in every retro

Every retro has a **Token cost** section with three lines: where the tokens went (largest threads, wakes, QA runs, by model), the top waste, and one concrete action. The signals script and the owner's usage numbers are the inputs; if no number exists, say so and estimate from thread length and wake counts. Actions the retro judges viable and feasible are not parked: they become issues and enter normal work under the WIP limit and the pull order (unblock, land ready, finish QA, new). Each action names the scorecard metric it should move, and the next retro checks whether the waste dropped.
