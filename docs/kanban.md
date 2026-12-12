# Lean Kanban

Botværk's flow is a board, not a calendar. There are no sprints and no due dates. Work moves when it is ready to move, and the toolkit shows where it waits.

## The board

The columns are the stages: **New, Ready, Build, Validate, Deliver, Operate**, and **Done** for closed issues. The `stage:*` label of an issue is the truth; the Project card follows it. An issue with no stage label is in New, a closed issue is in Done.

## WIP limit: the adaptive thread cap

Work in progress is limited by how many threads (Claude sessions, or people) can really work at the same time without stepping on each other. That is the cap. It is not a fixed number:

- Start with a small cap, for example the number of threads you can review.
- If PRs wait for review or overlap in the same files, lower the cap.
- If threads sit idle and review is quick, raise it.

Finish before you start: a new issue goes to Build only when a thread is free.

## The pull signal: a PASS gate comment

Nobody pushes work into the next stage. A stage pulls work when the gate comment of the stage before says `Verdict: PASS` (see the stage bot). A PASS is the signal that the next stage may take the issue. No PASS, no pull. A FAIL or CONCERNS stays where it is until it is fixed.

## What the toolkit gives you

All code is in `toolkit/botvaerk_kanban/`, Python standard library only.

| What | Use |
|---|---|
| Time per stage, lead time (first stage label to closed), blocked time (the `blocked` label) | `python3 -m botvaerk_kanban metrics --issue N` (run with `PYTHONPATH=toolkit`) |
| The Status column for labels and state | `python3 -m botvaerk_kanban column --labels stage:build --state open` |
| Alerts: blocked too long, or too long in one stage | `python3 -m botvaerk_kanban alerts --issue N --blocked-hours 72 --stage-hours build=168` |

Thresholds are in hours and only describe how long is too long to stay silent. They are not deadlines. A stage you leave out is never flagged. Time while an issue is closed does not count.

## Examples to copy

Botværk adds no workflow of its own for this. Copy what you need into your project:

- [`kanban/project-mover.yml.example`](kanban/project-mover.yml.example): keeps the Project card in the right Status column. It needs a secret `PROJECT_TOKEN`, a fine-grained token for this repository with **Projects read/write only**, and a variable `KANBAN_PROJECT_ID`. The job has `permissions: {}`.
- [`kanban/flow-alerts.yml.example`](kanban/flow-alerts.yml.example): on a label or comment event, keeps one alert comment up to date (`issues: write`, nothing else).

Pin every action and the Botværk checkout to a full commit SHA, in your project. Workflow files need the owner, so an agent does not add them by itself.

## Limits

- Lead time starts at the first stage label. Time before that is not counted.
- With two stage labels at once, the newest one is the current stage in the metrics, and the furthest one is the column.
- The alert fires on an event. If nothing happens on an issue, nothing is checked; that is on purpose.
