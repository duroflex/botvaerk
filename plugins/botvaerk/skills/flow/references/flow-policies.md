# Flow policies

Explicit policies for an agent factory: agents do the work, runners are the constraint, the owner's attention is the scarcest resource. Numbers are defaults; the profile overrides them (section `Flow policy`, one `- <name>: <number>` bullet each). The weekly check `weekly.flow-metrics` (toolkit, `lib/flow.py`) enforces the rules below and the flow report shows the numbers. No forecasting, no standups, no retro rituals: the report is the review.

## Classes of service
Every issue from `stage:ready` on carries exactly one label.

| Label | For | Rules | Target age (default) |
|---|---|---|---|
| `class:expedite` | incident, release blocker | may pre-empt anything; at most one open at a time; may exceed the Build cap by one | 1 day |
| `class:fixed-date` | has a real deadline (add `due:YYYY-MM-DD`) | pulled so it lands before the date; past the date is a breach | 7 days |
| `class:standard` | normal feature or fix | pulled by age order | 14 days |
| `class:intangible` | hygiene, cleanup, tooling | pulled only when a slot is free, but at least 1 in 5 pulls so it never starves | 30 days |

The target ages are defaults; the profile sets them (`Target age <class>: <days>`). Use the cycle-time p85 in the report to tune them.

## Pull order
Take the first that applies:
1. **Unblock** a blocked item (yours or a teammate's).
2. **Land** what is ready (reviewed, green, waiting for merge or release).
3. **Finish** QA and validation.
4. **Start new work**, only if Build is under its cap. Order: class (expedite, fixed-date, standard, intangible; but every 5th pull is intangible when one is ready), then age (oldest first).

**WIP cap:** 3 items in `stage:build` (`WIP cap`). It is hard: at the cap nothing new starts. Adaptive: when more than `Runner queue limit` (default 2) workflow runs are queued, the cap drops by one (never below 1), because more parallel branches only lengthen the queue. An open `class:expedite` item in Build raises the cap by one. Parked items do not count.

## Swarming
When an item is blocked, or older than its target age, nobody pulls new work. The agent that owns the next stage helps first:
- Blocked on CI or a conflict: Developer fixes or rebases; Flow looks at the queue.
- Blocked on review or QA: the reviewing or QA hat takes it before anything new.
- Blocked on another thread: the Flow manager contacts that thread and names the dependency.
- Blocked on the owner: Flow asks once, in one message with a recommendation, then counts it (below).
- Over age and not blocked: whoever has the free slot pairs on it; the author does not pull a new item meanwhile.

**A blocker needs a reason and an owner.** Reason is the label `blocked:<reason>`, one of:

| Reason | Meaning |
|---|---|
| `waiting-on-owner` | a decision or approval only the owner can give (the owner is implied) |
| `ci-queue` | waiting for a runner or a slow pipeline |
| `conflict` | merge conflict or overlapping PR |
| `other-thread` | depends on work in another thread or issue |
| `external` | a third party, service or person outside the factory |

Any reason except `waiting-on-owner` also needs a comment line `Unblock owner: @login` (who acts next). Remove the label the moment it is no longer true.

## Aging
Age of an open item is the time since its creation (stage labels are often set in bulk by bots, so they say nothing about elapsed time). Each Build or Validate item is compared with its class target (see above). Over it, there are three exits and no fourth:
1. **Finish** it (swarm).
2. **Unblock** it (reason and owner set, owner acts).
3. **Park** it: label `parked` and a comment line `Parked: <why, and what would restart it>`. Parked items leave WIP and the age check, and are looked at again at the next report.

## Metrics
Computed weekly from issues, label events and merged pull requests over the last 28 days, in the flow report. Each number below drives a decision; nothing else is reported.
- **Cycle time** p50, p85, p95 (per merged PR: opened to merged), and **throughput** (merged PRs) per week.
- **WIP** in flight (Build and Validate), and in Build against the cap.
- **Little's law check:** WIP divided by throughput is the cycle time the system implies. If it exceeds the measured mean by more than `Little tolerance` (default 1.5x), you have taken on more than the system finishes: stop pulling until WIP drops. Needs 3 merged PRs.
- **Flow efficiency:** share of PR cycle time not spent blocked (blocked days from labels).
- **Blocked days per reason**, and the **waiting-on-owner counter** with the age of the oldest. The owner's queue is the first place to look when cycle time grows.

## What fails the weekly check
An open issue from `stage:ready` on without exactly one class label (closed issues are never flagged); a blocker without a taxonomy reason, or without an owner line; a Build or Validate item over its target age (or past its `due:` date) that is not parked; a parked item without a `Parked:` line; more than one open expedite; Build over the cap; a Little's law breach. A failing check is the signal to swarm, not to raise the numbers.

## Lean: keep only what earns its place
The default is to delete, abstain or disable. Every workflow, script, check, label, doc and rule needs an owner and a value; if it is unused or unneeded, remove it. Adding something means removing something or saying why it is worth its cost. See `factory/references/clean-code.md`; the monthly cleanup issue is where unused things get listed and dropped.

Not done, on purpose: forecasting (percentiles of past cycle time are enough), standups and retros (the weekly report is the review), estimates (one small PR, or split it), per-class throughput.
