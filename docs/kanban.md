# Lean Kanban

Botværk's flow is a board, not a calendar. There are no sprints and no due dates. Work moves when it is ready to move, and the toolkit shows where it waits.

## The board

The columns are the stages: **New, Ready, Build, Validate, Deliver, Operate**, and **Done** for closed issues. The `stage:*` label of an issue is the truth; the Project card follows it. An issue with no stage label is in New, a closed issue is in Done.

## One portfolio Project, fed by outcomes

One GitHub Project can hold the work of several repositories. Only issues that carry the label `outcome` become cards, so the board shows results, not every small task. (The label name is a setting: use another word if you like, but use the same one everywhere.)

- Each repository gets its own copy of the mover workflow. All copies use the same `PROJECT_TOKEN` and `KANBAN_PROJECT_ID`. The job runs only when the issue has the label `outcome`.
- In the Project, add the built-in auto-add workflow once per repository, with the filter `label:outcome`. New outcomes then land on the board by themselves.
- The mover sets the Status column from the `stage:*` label, as above.
- Progress of an outcome comes from its sub-issues: the small tasks are sub-issues, and the card shows how many are done.
- There are no due dates, so there are no roadmap dates. The board shows flow, not a calendar.

## WIP limit: shared resources, not workers

Work in progress is limited by shared resources, not by how many workers there are. Agent threads are free capacity, so every slot is always filled. The limits are:

- the runner queue length (more parallel branches only lengthen the queue),
- items waiting on the Owner,
- one portfolio goal in Now.

"Stop starting, start finishing" applies to goals and Owner-facing work, not to agent threads. Idle threads swarm the current goal first, then pull Intangible work. The Build cap is a ceiling driven by the runner queue and Owner waits; the weekly flow report flags a slot that stays empty while items are ready.

## The pull signal: a PASS gate comment

Nobody pushes work into the next stage. A stage pulls work when the gate comment of the stage before says `Verdict: PASS` (see the stage bot). A PASS is the signal that the next stage may take the issue. No PASS, no pull. A FAIL or CONCERNS stays where it is until it is fixed.

## What the toolkit gives you

All code is in `toolkit/botvaerk_kanban/`, Python standard library only.

| What | Use |
|---|---|
| Time per stage, lead time (first stage label to closed), blocked time (the `blocked` label) | `python3 -m botvaerk_kanban metrics --issue N` (run with `PYTHONPATH=toolkit`) |
| The Status column for labels and state | `python3 -m botvaerk_kanban column --labels stage:build --state open` |
| Alerts: blocked too long, or too long in one stage | `python3 -m botvaerk_kanban alerts --issue N --blocked-hours 72 --stage-hours build=168` |

Thresholds are in hours and only describe how long is too long to stay silent. They are not deadlines. A stage you leave out is never flagged. An alert fires only when the age is strictly greater than the threshold (exactly 72h with a 72h limit is still quiet). Time while an issue is closed does not count: not in stage or blocked time, not in lead time (closed gaps are subtracted), and not in the age used for alerts, so an issue that is reopened gets no false alert.

**One rule for the current stage** (metrics, alerts and the Project column): of the `stage:*` labels on the issue, the furthest stage wins (New < Ready < Build < Validate < Deliver < Operate). The stage age starts when that stage label was last (re)applied, so re-applying an earlier stage label restarts the clock. Label names are compared in lower case.

## Examples to copy

Copy what you need into your project (Botværk runs the mover on itself in `.github/workflows/kanban-mover.yml`; it does nothing until the variable `KANBAN_PROJECT_ID` is set):

- [`kanban/project-mover.yml.example`](kanban/project-mover.yml.example): keeps the Project card of every `outcome` issue in the right Status column. It needs a secret `PROJECT_TOKEN`, a variable `KANBAN_PROJECT_ID`, and a token that can edit the Project. Projects is an account permission, not a repository one, so a fine-grained token "Projects, repo-only" is not certain to work. A user-owned Project may need a classic token with only the `project` scope. A private repository may also need Issues read. Try it once with a real token before you rely on it. The job has `permissions: {}`.
- [`kanban/flow-alerts.yml.example`](kanban/flow-alerts.yml.example): on a label or comment event, keeps one alert comment up to date (`issues: write`, nothing else).

Pin every action and the Botværk checkout to a full commit SHA, in your project. Workflow files need the owner, so an agent does not add them by itself.

## Limits

- Lead time starts at the first stage label. Time before that is not counted.
- With two stage labels at once, the furthest one wins everywhere (metrics, alerts and the column). Remove the old label when you move on.
- The alert fires on an event. If nothing happens on an issue, nothing is checked; that is on purpose.
