# Flow policies

Explicit policies for an agent factory: agents do the work, runners are the constraint, the owner's attention is the scarcest resource. Numbers are defaults; the profile overrides them (section `Flow policy`, one `- <name>: <number>` bullet each). The flow report (`scripts/flow_report.py`, using toolkit `lib/flow.py`; cadence: hourly, event of change; weekly summary for role skips) shows the numbers and lists every breach of the rules below; the report is the enforcement path, there is no separate check. No forecasting, no standups, no retro rituals: the report is the review.

## Classes of service
Every issue from `stage:ready` on carries exactly one label.

| Label | For | Rules | Target age (default) |
|---|---|---|---|
| `class:expedite` | incident, release blocker | may pre-empt anything; at most one open at a time; may exceed the Build cap by one; outside all quotas and excluded from the shares | 1 day |
| `class:defect` | anything already released that is found not to work as intended | pulled right after expedite, before standard; does not pre-empt; no quota, it takes what it needs | 5 days |
| `class:standard` | normal feature or fix: the rest, about 80% minus the defects | pulled by age order | 14 days |
| `class:intangible` | factory work (Botværk itself), scaling, efficiency, maintenance, hygiene, tooling | pulled only when a slot is free, but held to a 20% quota of finished work, both floor and cap (below), so it never starves and never crowds out the rest | 30 days |

**Class quotas:** `class:intangible` gets a 20% quota (`Intangible quota`, percent) of the finished work, by size and not by count (issues closed as completed, with a class label other than expedite, in the last 28 days), within a tolerance of 5 points (`Quota tolerance`). The quota is both a floor and a cap. Defect has no quota and takes what it needs; standard is the rest, about 80% minus the defects. Expedite is outside all quotas and excluded from the shares. An issue weighs `min(Size cap, max(1, additions + deletions + 10 * changed files + 20 * (complexity - 1)))` of the merged PR that closes it (`Closes #N` in its title or body); complexity is the number of distinct areas (first two path segments) the PR touches plus 5 per file under a merge-bot protected path (1 when the files cannot be read); the cap defaults to 1000, and an issue with no such PR, or whose PR cannot be read, is unsized and weighs 1; the report row says how many of the finished items are unsized. Only the newest 100 completed, classed issues with such a PR are sized per run, to limit API calls. The hourly flow report enforces it: with at least 5 such issues it flags an intangible share below quota minus tolerance (the next pull is intangible, when one is ready) or above quota plus tolerance (the next pull is defect or standard). It reports the intangible, defect and standard shares; defect and standard are never flagged.

**Default class:** the shares need data, so finished work is classed by rule: an existing single `class:*` label wins; else the label `bug` makes it defect; else the repo default (`standard`; set the env var `FLOW_DEFAULT_CLASS` on the report step to another class, an invalid value falls back to `standard`). Unlabelled finished work is counted by this rule; open unlabelled items from `stage:ready` are still flagged.

**Weight band:** from at least 8 weighted finished items in the fetched history (90 days), the band is [p15, p85] of their weights. The report counts items finished in the last 28 days under p15 (bundle candidates) and over p85 (split candidates), and flags a breach when more than 30% of them fall on one side: bundle related small items into one PR, or split large items, until work fits the band.

The target ages are defaults; the profile sets them (`Target age <class>: <days>`). Use the PR cycle-time p85 in the report to tune them.

## Pull order
Take the first that applies:
1. **Unblock** a blocked item (yours or a teammate's).
2. **Land** what is ready (reviewed, green, waiting for merge or release).
3. **Finish** QA and validation.
4. **Start new work** whenever Build is under its cap; never leave a slot idle while an item is ready. Idle slots swarm the current goal first, then pull Intangible work. Order: class (expedite, defect, standard, intangible), then age (oldest first), adjusted by the quota flags: intangible under quota, the next pull is intangible (when one is ready); intangible over quota, the next pull is defect or standard.

**WIP is limited by shared resources, not by workers.** Agent threads are free capacity, so every slot is always filled. The limits are (1) runner queue length, (2) items waiting on the Owner, (3) one portfolio goal in Now. "Stop starting, start finishing" applies to goals and Owner-facing work, not to agent threads. Idle threads swarm the current goal first, then pull Intangible work.

**Build cap:** a ceiling driven by those shared resources, not a worker-count limit: at the cap nothing new starts, below it a ready item is pulled at once (a slot left empty while items are ready is flagged as idle capacity). Adaptive by Actions queue: short (fewer than `Queue short below` queued runs, default 5, and median wait under `Wait short minutes`, default 1) gives `WIP cap short` (5); long (more than `Queue long above`, default 15, queued runs, or the oldest queued run waiting over `Wait long minutes`, default 5) gives `WIP cap long` (2); anything else gives `WIP cap medium` (3). The old `WIP cap` name still works and overrides the medium value. Signals used: the queued-run count and each queued run's age from `created_at` (first 100 runs); if the waits cannot be read the count alone decides, and if the count cannot be read the cap is medium. A runner pool being down is not read (no cheap signal). Items waiting on the Owner past the Owner-wait limit are reported, and the Owner-facing pull stops until they are answered. An open `class:expedite` item in Build raises the cap by one. Parked items do not count.

## Swarming
When an item is blocked, or older than its target age, nobody pulls new work. The agent that owns the next stage helps first:
- Blocked on CI or a conflict: Developer fixes or rebases; Flow looks at the queue.
- Blocked on review or QA: the reviewing or QA hat takes it before anything new.
- Blocked on another thread: the Flow manager contacts that thread and names the dependency.
- Blocked on the owner: Flow asks once, in one message with a recommendation, then counts it (below).
- Over age and not blocked: whoever has the free slot pairs on it; the author does not pull a new item meanwhile.
- Running longer than the PR cycle-time p85 and than `Split min age` (default 1 day, so a tiny p85 does not flag items only hours old) (and not already over its target age): the report says to split it into smaller items, so one item does not outgrow the usual PR size.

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
Age of an open item is the time since its first `stage:build` label event (else `stage:ready`; creation when there is none), so an old backlog item is not over age on arrival. Each Build or Validate item is compared with its class target (see above). Over it, there are three exits and no fourth:
1. **Finish** it (swarm).
2. **Unblock** it (reason and owner set, owner acts).
3. **Park** it: label `parked` and a comment line `Parked: <why, and what would restart it>`. Parked items leave WIP and the age check, and are looked at again at the next report.

## Metrics
Computed weekly over the last 28 days, in the flow report. **Cycle time and throughput are per merged PR (opened to merged); WIP, age and blockers are per issue.** The two are never combined (no Little's law, no flow efficiency). Each number below drives a decision; nothing else is reported.
- **Cycle time** p50, p85, p95 per merged PR, and **throughput** (merged PRs) per week.
- **WIP** in flight (Build and Validate), and in Build against the cap.
- **Class shares** (intangible, defect, standard) of finished work, by size, expedite excluded, against the intangible quota.
- **Weight band** p15-p85 and the small (bundle) and large (split) counts of finished items.
- **Blocked days per reason**, and the **waiting-on-owner counter** with the age of the oldest. The owner's queue is the first place to look when cycle time grows. Anything waiting on the owner for more than `Owner wait hours` (default 2) is a breach: a PR not opened by a bot and not labelled `merge:ready` (it waits on the merge bot) with a review requested from the owner or that targets `main` (the owner's merge) with green checks, a `blocked:waiting-on-owner` issue. The hourly flow report tells the owner with one comment on the waiting PR or issue, once per wait.

## What the weekly report flags
An open issue from `stage:ready` on without exactly one class label (closed issues are never flagged); a blocker without a taxonomy reason, or without an owner line; a Build or Validate item over its target age that is not parked; a parked item without a `Parked:` line; more than one open expedite; the intangible share of finished work (by size) outside its quota plus or minus the tolerance; a Build or Validate item that is not parked and has run longer than the PR cycle-time p85 (needs 5 merged PRs in the window); Build over the cap. A breach in the report is the signal to swarm, not to raise the numbers.

## Lean: keep only what earns its place
The default is to delete, abstain or disable. Every workflow, script, check, label, doc and rule needs an owner and a value; if it is unused or unneeded, remove it. Adding something means removing something or saying why it is worth its cost. See `factory/references/clean-code.md`; the monthly cleanup issue is where unused things get listed and dropped.

Not done, on purpose: forecasting (percentiles of past cycle time are enough), standups and retros (the weekly report is the review), estimates (one small PR, or split it), per-class throughput.
