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
trigger: ci-red
class: check
status: proposed
usefulness: 0
date: 2026-12-12
occurrences: 2
---
What: what went wrong.
Why: the cause.
Next time: the concrete step to do differently.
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
| `trigger` | What caught it: `qa-fail`, `ci-red` or `correction` (set by `record`) |
| `class` | `check` (repeated mechanical slip: wrong flag, broken snippet, bad path, quoting; ends as a lint or script check) or `lesson` (wrong approach; ends as a playbook rule) |
| `promoted` | Optional. Where the lesson became a playbook rule or script check; set when occurrences reach 2 and it is promoted |

## Loading

`python3 scripts/learning_ledger.py select --role R --area A [--files F1,F2] [--failure-type T] [--budget-words 2000]` prints the lessons to load before a task, best first. Each filter takes a comma list. A lesson is loaded when any given filter shares a tag with it, or its tag is `any`. Order: most matching tags first, then score `max(0, usefulness + 1) x recency` (recency halves every 90 days), then the newest. Loading stops at the soft word budget. `reverted` and `retired` lessons are never loaded. There is no cap on what is stored.

## Recording

`python3 scripts/learning_ledger.py record --id ID --role R --area A [--files F] --trigger {qa-fail,ci-red,correction} --class {lesson,check} --what "..." --why "..." --next "..."` writes `<id>.md` (status `proposed`, body What / Why / Next time). If the id exists, `occurrences` goes up and `date` is updated; the file is otherwise kept. Each call also appends `{date,id,trigger,class,repeat}` to `learning/misses.jsonl`. A one-off fumble fixed in the same turn is not recorded. `record` exits with an error (nothing written) when `--next` is a filler such as "be careful", "double-check", "pay attention" or "check again", or has fewer than 4 words, or when `--id` is not `[a-z0-9][a-z0-9-]*`.

`python3 scripts/learning_ledger.py promote` lists lessons seen 2 or more times that have no `promoted` field yet: for class `check` a ready lint/check issue title and body, for class `lesson` a note to promote to a playbook rule.

## Private ledger and log (projects)

By default the script uses `learning/ledger/` and `learning/misses.jsonl` next to itself. A project that calls botvaerk's script from a checkout points it at its own private files with env vars: `LEARNING_LEDGER=/path/to/project/learning/ledger` and `LEARNING_MISSES=/path/to/project/learning/misses.jsonl`. They apply to `select`, `record`, `promote`, `repeat-rate` and the weekly flow report.

## Metric

`python3 scripts/learning_ledger.py repeat-rate [--since DATE]` prints repeats / all records from `learning/misses.jsonl` as a percent and counts. The weekly flow report includes the last 7 days.

## Token cost in every retro

While the retro still runs (ADR 0165, amendment 2026-12-21), every retro has a **Token cost** section with three lines: where the tokens went (largest threads, wakes, QA runs, by model), the top waste, and one concrete action. The signals script and the owner's usage numbers are the inputs; if no number exists, say so and estimate from thread length and wake counts. Actions the retro judges viable and feasible are not parked: they become issues and enter normal work under the WIP limit and the pull order (unblock, land ready, finish QA, new). Each action names the scorecard metric it should move, and the next retro checks whether the waste dropped.
